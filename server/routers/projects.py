"""אזורי עבודה (פרויקטים) והוצאות. כל נתיב בודק שהמשתמש שותף בפרויקט ושיש לו את ההרשאה המתאימה.
המשימות עצמן (הצ'קליסט) נמצאות ב-routers/tasks.py."""
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session, aliased

from constants import (DEKEL_CATALOG, PERM_CREATE_PROJECT, PERM_DELETE_PROJECT, PERM_EDIT_PROJECT,
                       PERM_MANAGE_BUDGET, STATUS_DONE, STATUS_WAITING)
from server import storage
from server.auth import (can_see_all, create_file_token, get_current_user, get_project_for, require_permission,
                         visible_projects_query)
from server.checklist import load_graph
from server.db import get_db
from server.logging_setup import audit
from server.models import Expense, File, Project, ProjectMember, Task, User
from server.routers.tasks import apply_template, can_see_costs, contractor_names, task_out
from server.schemas import ExpenseCreate, ProjectCreate, ProjectDetail, ProjectSummary, ProjectUpdate

router = APIRouter(tags=["projects"])


# =========================================================
# סיכומים - מחושבים במסד בכמה שאילתות קבועות, בלי קשר למספר הפרויקטים
# =========================================================
def build_summaries(db: Session, projects: list[Project]) -> list[ProjectSummary]:
    ids = [p.id for p in projects]
    if not ids:
        return []
    expenses = dict(db.query(Expense.project_id, func.sum(Expense.final_price))
                    .filter(Expense.project_id.in_(ids)).group_by(Expense.project_id))
    task_costs = dict(db.query(Task.project_id, func.sum(Task.actual_cost))
                      .filter(Task.project_id.in_(ids)).group_by(Task.project_id))
    files = dict(db.query(File.project_id, func.count()).filter(File.project_id.in_(ids)).group_by(File.project_id))
    # רק "עלים" נספרים (משימות בלי תתי-משימות) - שלב עם 6 תתי-משימות הוא 6 משימות, לא 7
    child = aliased(Task)
    is_leaf = ~db.query(child.id).filter(child.parent_id == Task.id).exists()
    tasks, done, waiting = defaultdict(int), defaultdict(int), defaultdict(int)
    for pid, status, count in (db.query(Task.project_id, Task.status, func.count())
                               .filter(Task.project_id.in_(ids), is_leaf).group_by(Task.project_id, Task.status)):
        tasks[pid] += count
        if status == STATUS_DONE:
            done[pid] += count
        elif status == STATUS_WAITING:
            waiting[pid] += count
    graph = load_graph(db, ids)
    current_stage = {}
    for pid in ids:
        open_stage = next((r for r in graph.roots(pid) if graph.effective_status(r) != STATUS_DONE), None)
        current_stage[pid] = graph.tasks[open_stage].title if open_stage else None
    members = defaultdict(list)
    for pid, username in (db.query(ProjectMember.project_id, ProjectMember.username)
                          .filter(ProjectMember.project_id.in_(ids)).order_by(ProjectMember.username)):
        members[pid].append(username)

    result = []
    for p in projects:
        budget = p.initial_budget or 0.0
        expenses_total = float(expenses.get(p.id) or 0)
        costs = float(task_costs.get(p.id) or 0)
        used = expenses_total + costs
        total, completed = tasks[p.id], done[p.id]
        result.append(ProjectSummary(
            id=p.id, name=p.name, initial_budget=budget, members=members[p.id],
            spent=used, task_costs=costs, expenses_total=expenses_total,
            remaining=budget - used, spent_pct=used / budget * 100 if budget > 0 else 0.0,
            tasks=total, done=completed, open=total - completed,
            done_pct=completed / total * 100 if total else 100.0, waiting=waiting[p.id],
            files=files.get(p.id, 0), current_stage=current_stage.get(p.id),
        ))
    return result


def _validate_members(db: Session, usernames: list[str]) -> list[str]:
    usernames = sorted(set(usernames))
    known = {u for (u,) in db.query(User.username).filter(User.username.in_(usernames), User.is_active.is_(True))}
    unknown = set(usernames) - known
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown or inactive users: {', '.join(sorted(unknown))}")
    return usernames


def _set_members(project: Project, usernames: list[str], editor: User):
    if not can_see_all(editor) and editor.username not in usernames:
        usernames = usernames + [editor.username]  # מי שיוצר/עורך לא מוציא את עצמו בטעות מהפרויקט
    project.members = [ProjectMember(username=u) for u in usernames]


# =========================================================
# פרויקטים
# =========================================================
@router.get("/projects/", response_model=list[ProjectSummary])
def list_projects(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return build_summaries(db, visible_projects_query(db, user).order_by(Project.id).all())


@router.get("/projects/{project_id}", response_model=ProjectDetail)
def get_project(project_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    project = get_project_for(db, user, project_id)
    summary = build_summaries(db, [project])[0]
    file_list = []
    for f in project.files:
        sig = create_file_token(f.id)
        file_list.append({"id": f.id, "filename": f.filename, "uploaded_by": f.uploaded_by, "size": f.size,
                          "work_log_id": f.work_log_id, "view_url": f"/files/{f.id}/view?sig={sig}",
                          "download_url": f"/files/{f.id}/download?sig={sig}"})
    graph = load_graph(db, [project.id])
    show_costs, names = can_see_costs(user), contractor_names(db, graph)
    return ProjectDetail(
        **summary.model_dump(),
        task_list=[task_out(graph, t, show_costs, names) for t in graph.tasks],
        expense_list=[{"id": e.id, "catalog_id": e.catalog_id, "title": e.title, "final_price": e.final_price}
                      for e in project.expenses],
        file_list=file_list,
    )


@router.post("/projects/", response_model=ProjectSummary, status_code=201)
def create_project(req: ProjectCreate, user: User = Depends(require_permission(PERM_CREATE_PROJECT)),
                   db: Session = Depends(get_db)):
    project = Project(name=req.name, initial_budget=req.initial_budget)
    _set_members(project, _validate_members(db, req.members), user)
    db.add(project)
    db.flush()
    if req.template:
        apply_template(db, project, req.template)
    db.commit()
    return build_summaries(db, [project])[0]


@router.patch("/projects/{project_id}", response_model=ProjectSummary)
def update_project(project_id: int, req: ProjectUpdate, user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    project = get_project_for(db, user, project_id, PERM_EDIT_PROJECT)
    if req.name is not None:
        project.name = req.name.strip()
    if req.initial_budget is not None:
        project.initial_budget = req.initial_budget
    if req.members is not None:
        _set_members(project, _validate_members(db, req.members), user)
    db.commit()
    return build_summaries(db, [project])[0]


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    project = get_project_for(db, user, project_id, PERM_DELETE_PROJECT)
    stored = [f.storage_path for f in project.files]
    name = project.name
    db.delete(project)  # ה-cascade מוחק גם משימות, הוצאות, קבצים ושותפים
    db.commit()
    audit.info("Project deleted id=%s name=%s files=%s by=%s", project_id, name, len(stored), user.username)
    for path in stored:  # מחיקה מהדיסק רק אחרי שהמחיקה במסד הצליחה
        storage.delete_stored(path)


# =========================================================
# הוצאות
# =========================================================
@router.post("/projects/{project_id}/expenses/", status_code=201)
def add_expense(project_id: int, req: ExpenseCreate, user: User = Depends(get_current_user),
                db: Session = Depends(get_db)):
    project = get_project_for(db, user, project_id, PERM_MANAGE_BUDGET)
    item = DEKEL_CATALOG[req.catalog_id]
    expense = Expense(project_id=project.id, catalog_id=req.catalog_id, title=item["title"],
                      final_price=req.custom_price if req.custom_price is not None else item["default_price"])
    db.add(expense)
    db.commit()
    return {"id": expense.id}


@router.delete("/projects/{project_id}/expenses/{expense_id}", status_code=204)
def delete_expense(project_id: int, expense_id: int, user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    project = get_project_for(db, user, project_id, PERM_MANAGE_BUDGET)
    expense = db.query(Expense).filter_by(id=expense_id, project_id=project.id).first()
    if expense is None:
        raise HTTPException(status_code=404, detail="Expense not found")
    db.delete(expense)
    db.commit()
