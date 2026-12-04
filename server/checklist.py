"""לוגיקת הצ'קליסט: עץ משימות, חישובים כלפי מעלה, נעילה לפי תלויות ומניעת מעגלים.

כללים:
- משימה בלי תתי-משימות ("עלה") - הסטטוס שלה נקבע ידנית.
- משימה עם תתי-משימות - הסטטוס שלה מחושב מתתי-המשימות (effective_status), לא נשמר.
- התקדמות = כמה עלים הושלמו מתוך כל העלים שתחת המשימה.
- עלות כוללת = העלות של המשימה עצמה + העלויות של כל מה שתחתיה.
- תלות: X מחכה ל-Y = X (וכל מה שתחת X) לא מתחילים עד ש-Y (וכל מה שתחתיו) הושלמו.
  משימה "נעולה" אם יש לה, או לאחת ממשימות האב שלה, תלות שעוד לא הושלמה.
"""
from collections import defaultdict
from decimal import Decimal

from sqlalchemy.orm import Session

from constants import MAX_TASK_DEPTH, STATUS_DONE, STATUS_IN_PROGRESS, STATUS_NOT_STARTED, STATUS_WAITING
from server.models import Task, TaskDependency


def derive_status(child_statuses):
    """סטטוס של משימת אב לפי תתי-המשימות שלה."""
    statuses = list(child_statuses)
    if not statuses:
        return STATUS_NOT_STARTED
    if all(s == STATUS_DONE for s in statuses):
        return STATUS_DONE
    if any(s == STATUS_IN_PROGRESS for s in statuses):
        return STATUS_IN_PROGRESS
    if any(s == STATUS_WAITING for s in statuses):
        return STATUS_WAITING
    if any(s == STATUS_DONE for s in statuses):
        return STATUS_IN_PROGRESS  # חלק הושלם וחלק עוד לא התחיל
    return STATUS_NOT_STARTED


class TaskGraph:
    """כל המשימות והתלויות של פרויקט אחד (או כמה) בזיכרון - שתי שאילתות, וכל החישובים בפייתון."""

    def __init__(self, tasks, dependencies):
        self.tasks = {t.id: t for t in tasks}
        self.children = defaultdict(list)
        for t in sorted(tasks, key=lambda t: (t.position or 0, t.title or "")):
            if t.parent_id and t.parent_id in self.tasks:
                self.children[t.parent_id].append(t.id)
        self.deps = defaultdict(set)
        for task_id, depends_on_id in dependencies:
            if task_id in self.tasks and depends_on_id in self.tasks:
                self.deps[task_id].add(depends_on_id)
        self._status = {}

    # ---------------- מבנה ----------------
    def roots(self, project_id=None):
        roots = [t for t in self.tasks.values()
                 if not t.parent_id and (project_id is None or t.project_id == project_id)]
        return [t.id for t in sorted(roots, key=lambda t: (t.position or 0, t.title or ""))]

    def is_leaf(self, task_id):
        return not self.children.get(task_id)

    def ancestors(self, task_id):
        """משימות האב, מהקרובה ביותר ועד השלב הראשי."""
        result, current = [], self.tasks[task_id].parent_id
        while current and current in self.tasks:
            result.append(current)
            current = self.tasks[current].parent_id
        return result

    def depth(self, task_id):
        return len(self.ancestors(task_id)) + 1

    def descendants(self, task_id):
        result, stack = [], list(self.children.get(task_id, []))
        while stack:
            current = stack.pop()
            result.append(current)
            stack.extend(self.children.get(current, []))
        return result

    def subtree_height(self, task_id):
        kids = self.children.get(task_id, [])
        return 1 + max((self.subtree_height(k) for k in kids), default=0)

    def leaves(self, task_id):
        if self.is_leaf(task_id):
            return [task_id]
        return [leaf for k in self.children[task_id] for leaf in self.leaves(k)]

    def path(self, task_id):
        """כותרות משימות האב, מהשלב הראשי ועד האב הישיר."""
        return [self.tasks[a].title for a in reversed(self.ancestors(task_id))]

    # ---------------- סטטוס, התקדמות ועלות ----------------
    def effective_status(self, task_id):
        if task_id not in self._status:
            if self.is_leaf(task_id):
                self._status[task_id] = self.tasks[task_id].status or STATUS_NOT_STARTED
            else:
                self._status[task_id] = derive_status(self.effective_status(k) for k in self.children[task_id])
        return self._status[task_id]

    def progress(self, task_id):
        leaves = self.leaves(task_id)
        done = sum(self.tasks[leaf].status == STATUS_DONE for leaf in leaves)
        return done, len(leaves)

    def total_cost(self, task_id):
        own = self.tasks[task_id].actual_cost or Decimal(0)
        return own + sum((self.total_cost(k) for k in self.children.get(task_id, [])), Decimal(0))

    # ---------------- תלויות ----------------
    def unmet_prerequisites(self, task_id):
        """התלויות שעוד לא הושלמו - של המשימה עצמה ושל כל משימות האב שלה."""
        unmet = []
        for owner in [task_id, *self.ancestors(task_id)]:
            for dep in sorted(self.deps.get(owner, ()), key=lambda d: self.tasks[d].position or 0):
                if self.effective_status(dep) != STATUS_DONE and dep not in unmet:
                    unmet.append(dep)
        return unmet

    def _waits_on(self, task_id):
        """על מה המשימה מחכה בפועל: התלויות שלה ושל האבות שלה, כולל כל מה שתחת כל תלות."""
        result = set()
        for owner in [task_id, *self.ancestors(task_id)]:
            for dep in self.deps.get(owner, ()):
                result.add(dep)
                result.update(self.descendants(dep))
        return result

    def dependency_error(self, task_id, depends_on_id):
        """מחזיר הסבר (באנגלית, לשרת) אם התלות לא חוקית, אחרת None."""
        if task_id == depends_on_id:
            return "A task cannot depend on itself"
        task, other = self.tasks.get(task_id), self.tasks.get(depends_on_id)
        if task is None or other is None or task.project_id != other.project_id:
            return "Both tasks must belong to the same project"
        if depends_on_id in self.ancestors(task_id) or depends_on_id in self.descendants(task_id):
            return "A task cannot depend on its own parent or subtask"
        if depends_on_id in self.deps.get(task_id, ()):
            return "Dependency already exists"
        # מעגל: אם Y (או משהו שתחתיו) כבר מחכה, ישירות או בעקיפין, ל-X או למשהו שתחתיו
        target = {task_id, *self.descendants(task_id)}
        frontier = [depends_on_id, *self.descendants(depends_on_id)]
        seen = set()
        while frontier:
            current = frontier.pop()
            if current in target:
                return "This dependency would create a cycle"
            if current in seen:
                continue
            seen.add(current)
            frontier.extend(self._waits_on(current))
        return None

    def move_error(self, task_id, new_parent_id):
        if new_parent_id is None:
            return None if self.subtree_height(task_id) <= MAX_TASK_DEPTH else "Too deep"
        if new_parent_id == task_id or new_parent_id in self.descendants(task_id):
            return "A task cannot be moved under itself"
        if self.tasks[new_parent_id].project_id != self.tasks[task_id].project_id:
            return "Parent must belong to the same project"
        if self.depth(new_parent_id) + self.subtree_height(task_id) > MAX_TASK_DEPTH:
            return f"Checklist depth is limited to {MAX_TASK_DEPTH} levels"
        return None


def load_graph(db: Session, project_ids) -> TaskGraph:
    project_ids = list(project_ids)
    if not project_ids:
        return TaskGraph([], [])
    tasks = db.query(Task).filter(Task.project_id.in_(project_ids)).all()
    ids = [t.id for t in tasks]
    deps = (db.query(TaskDependency.task_id, TaskDependency.depends_on_id)
            .filter(TaskDependency.task_id.in_(ids)).all()) if ids else []
    return TaskGraph(tasks, deps)
