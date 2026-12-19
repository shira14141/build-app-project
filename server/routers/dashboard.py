"""נתונים למסכי הסיכום: לוח בקרה הנהלה, ומשימות פתוחות למסך 'היום'.
רק על הפרויקטים שהמשתמש רשאי לראות. נספרות רק משימות "עלה" (בלי תתי-משימות)."""
from collections import Counter

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from constants import PERM_VIEW_DASHBOARD, STATUSES, STATUS_DONE
from server.auth import get_current_user, require_permission, visible_projects_query
from server.checklist import load_graph
from server.db import get_db
from server.models import Project, User
from server.routers.projects import build_summaries
from server.routers.tasks import can_see_costs, contractor_names, task_out
from server.schemas import DashboardOut, OpenTaskOut

router = APIRouter(tags=["dashboard"])


@router.get("/dashboard/summary", response_model=DashboardOut)
def dashboard_summary(user: User = Depends(require_permission(PERM_VIEW_DASHBOARD)), db: Session = Depends(get_db)):
    projects = visible_projects_query(db, user).order_by(Project.id).all()
    graph = load_graph(db, [p.id for p in projects])
    leaves = [t for t in graph.tasks.values() if graph.is_leaf(t.id)]
    status_counts = {s: 0 for s in STATUSES}
    status_counts.update(Counter(t.status for t in leaves if t.status in status_counts))
    open_by_assignee = dict(Counter(t.assigned_to for t in leaves if t.status != STATUS_DONE and t.assigned_to))
    return DashboardOut(projects=build_summaries(db, projects), status_counts=status_counts,
                        open_by_assignee=open_by_assignee)


@router.get("/tasks/open", response_model=list[OpenTaskOut])
def open_tasks(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """כל המשימות הפתוחות (עלים שלא הושלמו) בפרויקטים שהמשתמש רואה, עם שם הפרויקט, המסלול בעץ
    ומצב הנעילה. המסך 'היום' מציג מהן את שלי, ולמנהלים גם את הדחופות של אחרים."""
    names = dict(visible_projects_query(db, user).with_entities(Project.id, Project.name))
    graph = load_graph(db, names)
    show_costs, contractors = can_see_costs(user), contractor_names(db, graph)
    rows = [t for t in graph.tasks.values() if graph.is_leaf(t.id) and t.status != STATUS_DONE]
    rows.sort(key=lambda t: (-(t.priority or 3), names[t.project_id], t.position or 0))
    return [OpenTaskOut(**task_out(graph, t.id, show_costs, contractors), project_id=t.project_id,
                        project_name=names[t.project_id]) for t in rows]
