"""הצ'קליסט: משימות ותתי-משימות, סטטוס והערה, עלות, תלויות, סדר, היסטוריה ותבניות.

הרשאות:
- הוספה, מחיקה, הזזה, תלויות ושינוי פרטי משימה - ניהול משימות.
- סטטוס והערת סטטוס - ניהול משימות, או האחראי הפנימי על המשימה.
- עלות בפועל - הרשאת עלויות (מי שאין לו אותה גם לא רואה עלויות).
- התחלת משימה נעולה (תלות שלא הושלמה) - רק עם הרשאת עקיפה וסיבה, שנרשמת בהיסטוריה.
"""
import datetime as dt
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from constants import (CHECKLIST_TEMPLATES, MAX_TASK_DEPTH, PERFORMER_EXTERNAL, PERFORMER_INTERNAL,
                       PERM_MANAGE_COSTS, PERM_MANAGE_TASKS, PERM_OVERRIDE_DEPENDENCIES, PERM_UPDATE_OWN_TASKS,
                       STATUS_NOT_STARTED, has_permission)
from server.auth import get_current_user, get_project_for, require
from server.checklist import TaskGraph, load_graph
from server.db import get_db
from server.logging_setup import audit
from server.models import Contractor, Project, Task, TaskDependency, TaskUpdate, User
from server.schemas import (ChecklistOut, DependencyCreate, TaskBulkUpdate, TaskCreate, TaskHistoryItem, TaskMove,
                            TaskPatch, TemplateApply)

router = APIRouter(tags=["checklist"])


# =========================================================
# הצגה
# =========================================================
def can_see_costs(user: User) -> bool:
    return has_permission(user.role, PERM_MANAGE_COSTS)


def _money(value):
    return None if value is None else float(value)


def contractor_names(db: Session, graph: TaskGraph) -> dict:
    ids = {t.contractor_id for t in graph.tasks.values() if t.contractor_id}
    if not ids:
        return {}
    return dict(db.query(Contractor.id, Contractor.name).filter(Contractor.id.in_(ids)))


def task_out(graph: TaskGraph, task_id: str, show_costs: bool, names: dict) -> dict:
    t = graph.tasks[task_id]
    unmet = graph.unmet_prerequisites(task_id)
    return {
        "id": t.id, "title": t.title, "parent_id": t.parent_id, "position": t.position or 0,
        "assigned_to": t.assigned_to, "performer_type": t.performer_type or PERFORMER_INTERNAL,
        "contractor_id": t.contractor_id, "contractor_name": names.get(t.contractor_id),
        "priority": t.priority or 3, "status": graph.effective_status(task_id), "is_leaf": graph.is_leaf(task_id),
        "status_note": t.status_note, "status_since": t.status_since,
        "actual_cost": _money(t.actual_cost) if show_costs else None,
        "depends_on": sorted(graph.deps.get(task_id, ())),
        "waiting_for": [graph.tasks[d].title for d in unmet], "locked": bool(unmet),
        "path": graph.path(task_id),
    }


def checklist_node(graph: TaskGraph, task_id: str, show_costs: bool, names: dict) -> dict:
    done, total = graph.progress(task_id)
    return {
        **task_out(graph, task_id, show_costs, names),
        "depth": graph.depth(task_id), "leaves": total, "done_leaves": done,
        "progress_pct": done / total * 100 if total else 0.0,
        "total_cost": _money(graph.total_cost(task_id)) if show_costs else None,
        "children": [checklist_node(graph, k, show_costs, names) for k in graph.children.get(task_id, [])],
    }


def _get_task(db: Session, project: Project, task_id: str) -> Task:
    task = db.query(Task).filter_by(id=task_id, project_id=project.id).first()
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


def _record(db: Session, task: Task, user: User, old_status=None, new_status=None, note=None, cost=None,
            override_reason=None):
    db.add(TaskUpdate(task_id=task.id, at=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None), by=user.username,
                      old_status=old_status, new_status=new_status, note=note, cost=cost,
                      override_reason=override_reason))


@router.get("/projects/{project_id}/checklist", response_model=ChecklistOut)
def get_checklist(project_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    project = get_project_for(db, user, project_id)
    graph = load_graph(db, [project.id])
    show_costs, names = can_see_costs(user), contractor_names(db, graph)
    roots = graph.roots(project.id)
    leaves = [leaf for r in roots for leaf in graph.leaves(r)]
    done = sum(graph.tasks[leaf].status == "done" for leaf in leaves)
    return ChecklistOut(
        project_id=project.id, nodes=[checklist_node(graph, r, show_costs, names) for r in roots],
        leaves=len(leaves), done_leaves=done, progress_pct=done / len(leaves) * 100 if leaves else 0.0,
        total_cost=_money(sum((graph.total_cost(r) for r in roots), Decimal(0))) if show_costs else None,
    )


# =========================================================
# כללי עדכון - משותפים לעדכון בודד ולעריכה בטבלה
# =========================================================
def _validate_people(db: Session, project: Project, task: Task, fields: dict):
    """בודק ומחיל שדות 'מי מבצע': אחראי פנימי, סוג מבצע וקבלן."""
    if "assigned_to" in fields and fields["assigned_to"] is not None \
            and fields["assigned_to"] not in project.member_names:
        raise HTTPException(status_code=422, detail="Assignee must be a member of the project")
    performer = fields.get("performer_type", task.performer_type or PERFORMER_INTERNAL)
    contractor_id = fields.get("contractor_id", task.contractor_id)
    if performer == PERFORMER_EXTERNAL:
        if contractor_id is None:
            raise HTTPException(status_code=422, detail="External performer requires a contractor")
        contractor = db.get(Contractor, contractor_id)
        if contractor is None or not contractor.is_active:
            raise HTTPException(status_code=422, detail="Unknown or inactive contractor")
    else:
        contractor_id = None  # צוות פנימי - אין קבלן
    fields["performer_type"], fields["contractor_id"] = performer, contractor_id


def _apply_status(db: Session, graph: TaskGraph, task: Task, user: User, new_status: str,
                  note_given: bool, note, override_reason=None):
    own = task.assigned_to == user.username and has_permission(user.role, PERM_UPDATE_OWN_TASKS)
    if not (has_permission(user.role, PERM_MANAGE_TASKS) or own):
        raise HTTPException(status_code=403, detail="Permission denied")
    old_status = task.status or STATUS_NOT_STARTED
    if not graph.is_leaf(task.id):
        if new_status != graph.effective_status(task.id):
            raise HTTPException(status_code=422,
                                detail="Status of a task with subtasks is computed from its subtasks")
        new_status = old_status  # רק הערה - הסטטוס השמור של משימת אב לא משתנה
    used_override = None
    if new_status != old_status:
        unmet = graph.unmet_prerequisites(task.id)
        starting = old_status == STATUS_NOT_STARTED and new_status != STATUS_NOT_STARTED
        if unmet and starting:
            reason = (override_reason or "").strip()
            if not (reason and has_permission(user.role, PERM_OVERRIDE_DEPENDENCIES)):
                titles = ", ".join(graph.tasks[d].title for d in unmet)
                raise HTTPException(status_code=409, detail=f"Task is locked until prerequisites are done: {titles}")
            used_override = reason
        task.status = new_status
        task.status_since = dt.date.today()
        graph._status.pop(task.id, None)
    clean_note = (note or "").strip() or None
    if note_given:
        task.status_note = clean_note
    elif new_status != old_status:
        task.status_note = None  # הערה ישנה לא מתאימה לסטטוס החדש
    if new_status != old_status or note_given or used_override:
        _record(db, task, user, old_status, new_status if new_status != old_status else None,
                clean_note if note_given else None, override_reason=used_override)
        if used_override:
            audit.warning("Dependency override task=%s by=%s reason=%s", task.id, user.username, used_override)


# =========================================================
# הוספה ועדכון
# =========================================================
@router.post("/projects/{project_id}/tasks/", status_code=201)
def add_task(project_id: int, req: TaskCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    project = get_project_for(db, user, project_id, PERM_MANAGE_TASKS)
    graph = load_graph(db, [project.id])
    if req.parent_id is not None:
        if req.parent_id not in graph.tasks:
            raise HTTPException(status_code=404, detail="Parent task not found")
        if graph.depth(req.parent_id) >= MAX_TASK_DEPTH:
            raise HTTPException(status_code=422, detail=f"Checklist depth is limited to {MAX_TASK_DEPTH} levels")
    siblings = graph.children.get(req.parent_id, []) if req.parent_id else graph.roots(project.id)
    fields = {"assigned_to": req.assigned_to, "performer_type": req.performer_type, "contractor_id": req.contractor_id}
    task = Task(id=str(uuid.uuid4()), project_id=project.id, parent_id=req.parent_id, title=req.title,
                priority=req.priority, status=STATUS_NOT_STARTED,
                position=max((graph.tasks[s].position or 0 for s in siblings), default=-1) + 1)
    _validate_people(db, project, task, fields)
    for name, value in fields.items():
        setattr(task, name, value)
    db.add(task)
    db.flush()
    if req.depends_on:
        graph = load_graph(db, [project.id])
        for dep in dict.fromkeys(req.depends_on):
            error = graph.dependency_error(task.id, dep)
            if error:
                db.rollback()
                raise HTTPException(status_code=422, detail=error)
            db.add(TaskDependency(task_id=task.id, depends_on_id=dep))
            graph.deps[task.id].add(dep)
    db.commit()
    return {"id": task.id}


@router.patch("/projects/{project_id}/tasks/{task_id}")
def update_task(project_id: int, task_id: str, req: TaskPatch, user: User = Depends(get_current_user),
                db: Session = Depends(get_db)):
    project = get_project_for(db, user, project_id)
    task = _get_task(db, project, task_id)
    sent = req.model_fields_set
    detail_fields = {name: getattr(req, name) for name in
                     ("title", "assigned_to", "performer_type", "contractor_id", "priority") if name in sent}
    detail_fields = {k: v for k, v in detail_fields.items() if v != getattr(task, k)}
    if detail_fields:
        require(user, PERM_MANAGE_TASKS)
        if "title" in detail_fields and detail_fields["title"] is None:
            raise HTTPException(status_code=422, detail="Title cannot be empty")
        _validate_people(db, project, task, detail_fields)
        for name, value in detail_fields.items():
            setattr(task, name, value)

    graph = load_graph(db, [project.id])
    if "status" in sent or "status_note" in sent:
        # בלי סטטוס בבקשה = עדכון הערה בלבד; למשימת אב - לפי הסטטוס המחושב שלה
        new_status = req.status if req.status is not None else graph.effective_status(task.id)
        _apply_status(db, graph, task, user, new_status, "status_note" in sent, req.status_note,
                      req.override_reason)

    if "actual_cost" in sent:
        require(user, PERM_MANAGE_COSTS)
        new_cost = None if req.actual_cost is None else Decimal(str(req.actual_cost)).quantize(Decimal("0.01"))
        if new_cost != task.actual_cost:
            task.actual_cost = new_cost
            _record(db, task, user, cost=new_cost)
    db.commit()
    return {"id": task.id, "status": graph.effective_status(task.id)}


@router.patch("/projects/{project_id}/tasks/")
def bulk_update_tasks(project_id: int, req: TaskBulkUpdate, user: User = Depends(get_current_user),
                      db: Session = Depends(get_db)):
    """עריכה בטבלה: הכל או כלום. אותם כללים כמו בעדכון בודד (בלי עקיפת תלויות)."""
    project = get_project_for(db, user, project_id)
    graph = load_graph(db, [project.id])
    changed = 0
    for update in req.updates:
        task = graph.tasks.get(update.id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        fields = {name: getattr(update, name) for name in ("title", "assigned_to", "priority")
                  if getattr(update, name) is not None and getattr(update, name) != getattr(task, name)}
        if fields:
            require(user, PERM_MANAGE_TASKS)
            _validate_people(db, project, task, fields)
            for name, value in fields.items():
                setattr(task, name, value)
        note = (update.status_note or "").strip()
        status_changed = update.status is not None and update.status != task.status
        note_changed = bool(note) and note != (task.status_note or "")
        if status_changed or note_changed:
            _apply_status(db, graph, task, user, update.status or task.status, note_changed, note)
        changed += bool(fields or status_changed or note_changed)
    db.commit()
    return {"updated": changed}


@router.delete("/projects/{project_id}/tasks/{task_id}", status_code=204)
def delete_task(project_id: int, task_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    project = get_project_for(db, user, project_id, PERM_MANAGE_TASKS)
    db.delete(_get_task(db, project, task_id))  # כולל כל תתי-המשימות, התלויות וההיסטוריה שלהן
    db.commit()


# =========================================================
# מבנה: הזזה ותלויות
# =========================================================
def _renumber(graph: TaskGraph, ids):
    for position, task_id in enumerate(ids):
        graph.tasks[task_id].position = position


@router.post("/projects/{project_id}/tasks/{task_id}/move")
def move_task(project_id: int, task_id: str, req: TaskMove, user: User = Depends(get_current_user),
              db: Session = Depends(get_db)):
    project = get_project_for(db, user, project_id, PERM_MANAGE_TASKS)
    graph = load_graph(db, [project.id])
    if task_id not in graph.tasks:
        raise HTTPException(status_code=404, detail="Task not found")
    if req.parent_id is not None and req.parent_id not in graph.tasks:
        raise HTTPException(status_code=404, detail="Parent task not found")
    error = graph.move_error(task_id, req.parent_id)
    if error:
        raise HTTPException(status_code=422, detail=error)
    task = graph.tasks[task_id]
    old_siblings = [s for s in (graph.children.get(task.parent_id, []) if task.parent_id
                                else graph.roots(project.id)) if s != task_id]
    new_siblings = [s for s in (graph.children.get(req.parent_id, []) if req.parent_id
                                else graph.roots(project.id)) if s != task_id]
    new_siblings.insert(min(req.position, len(new_siblings)), task_id)
    task.parent_id = req.parent_id
    _renumber(graph, old_siblings)
    _renumber(graph, new_siblings)
    # תלות בין משימה למשימת אב/תת-משימה שלה אסורה - בודקים שההזזה לא יצרה כזו
    moved = TaskGraph(list(graph.tasks.values()), [(t, d) for t, ds in graph.deps.items() for d in ds])
    for t, ds in moved.deps.items():
        for d in ds:
            if d in moved.ancestors(t) or d in moved.descendants(t):
                db.rollback()
                raise HTTPException(status_code=422, detail="Move would make a task depend on its own parent")
    db.commit()
    return {"id": task_id, "parent_id": req.parent_id, "position": task.position}


@router.post("/projects/{project_id}/tasks/{task_id}/dependencies", status_code=201)
def add_dependency(project_id: int, task_id: str, req: DependencyCreate, user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    project = get_project_for(db, user, project_id, PERM_MANAGE_TASKS)
    graph = load_graph(db, [project.id])
    if task_id not in graph.tasks:
        raise HTTPException(status_code=404, detail="Task not found")
    error = graph.dependency_error(task_id, req.depends_on_id)
    if error:
        raise HTTPException(status_code=422, detail=error)
    db.add(TaskDependency(task_id=task_id, depends_on_id=req.depends_on_id))
    db.commit()
    return {"task_id": task_id, "depends_on_id": req.depends_on_id}


@router.delete("/projects/{project_id}/tasks/{task_id}/dependencies/{depends_on_id}", status_code=204)
def remove_dependency(project_id: int, task_id: str, depends_on_id: str, user: User = Depends(get_current_user),
                      db: Session = Depends(get_db)):
    project = get_project_for(db, user, project_id, PERM_MANAGE_TASKS)
    _get_task(db, project, task_id)
    deleted = db.query(TaskDependency).filter_by(task_id=task_id, depends_on_id=depends_on_id).delete()
    if not deleted:
        raise HTTPException(status_code=404, detail="Dependency not found")
    db.commit()


# =========================================================
# היסטוריה ותבניות
# =========================================================
@router.get("/projects/{project_id}/tasks/{task_id}/history", response_model=list[TaskHistoryItem])
def task_history(project_id: int, task_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    project = get_project_for(db, user, project_id)
    _get_task(db, project, task_id)
    show_costs = can_see_costs(user)
    rows = db.query(TaskUpdate).filter_by(task_id=task_id).order_by(TaskUpdate.at.desc(), TaskUpdate.id.desc())
    result = []
    for r in rows:
        if r.cost is not None and not show_costs and not (r.new_status or r.note or r.override_reason):
            continue  # עדכון עלות בלבד - לא מוצג למי שלא רואה עלויות
        result.append(TaskHistoryItem(at=r.at, by=r.by, old_status=r.old_status, new_status=r.new_status,
                                      note=r.note, cost=_money(r.cost) if show_costs else None,
                                      override_reason=r.override_reason))
    return result


def apply_template(db: Session, project: Project, key: str) -> list[str]:
    """יוצר את שלבי התבנית אחרי השלבים הקיימים. בתבנית רציפה כל שלב תלוי בקודם. מחזיר את מזהי השלבים."""
    template = CHECKLIST_TEMPLATES.get(key)
    if template is None:
        raise HTTPException(status_code=422, detail="Unknown checklist template")
    graph = load_graph(db, [project.id])
    position = max((graph.tasks[r].position or 0 for r in graph.roots(project.id)), default=-1) + 1

    def create(title, parent_id, pos):
        task = Task(id=str(uuid.uuid4()), project_id=project.id, parent_id=parent_id, title=title, priority=3,
                    status=STATUS_NOT_STARTED, position=pos, performer_type=PERFORMER_INTERNAL)
        db.add(task)
        return task.id

    def create_children(items, parent_id):
        for i, item in enumerate(items):
            title, sub = (item, []) if isinstance(item, str) else item
            child_id = create(title, parent_id, i)
            create_children(sub, child_id)

    stage_ids = []
    for offset, (title, items) in enumerate(template["stages"]):
        stage_id = create(title, None, position + offset)
        create_children(items, stage_id)
        stage_ids.append(stage_id)
    db.flush()
    if template.get("sequential"):
        for previous, current in zip(stage_ids, stage_ids[1:]):
            db.add(TaskDependency(task_id=current, depends_on_id=previous))
    return stage_ids


@router.post("/projects/{project_id}/checklist/template", status_code=201)
def add_template(project_id: int, req: TemplateApply, user: User = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    project = get_project_for(db, user, project_id, PERM_MANAGE_TASKS)
    stage_ids = apply_template(db, project, req.template)
    db.commit()
    return {"stages": stage_ids}
