"""סכמות Pydantic: ולידציה לכל קלט שמגיע מהלקוח, ומבנה קבוע לכל תשובה."""
import datetime as dt
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from constants import (DEKEL_CATALOG, MAX_CREW_ROWS, MAX_WORKERS_PER_ROW, MIN_PASSWORD_LENGTH, ROLE_ADMIN,
                       PERFORMER_EXTERNAL, PERFORMER_INTERNAL, ROLE_CONTRACTOR, ROLE_MANAGER, ROLE_VIEWER,
                       STATUS_DONE, STATUS_IN_PROGRESS, STATUS_NOT_STARTED, STATUS_WAITING, WEATHER_OPTIONS)

Status = Literal[STATUS_NOT_STARTED, STATUS_IN_PROGRESS, STATUS_WAITING, STATUS_DONE]
PersonalStatus = Literal[STATUS_NOT_STARTED, STATUS_IN_PROGRESS, STATUS_DONE]
Performer = Literal[PERFORMER_INTERNAL, PERFORMER_EXTERNAL]
Role = Literal[ROLE_ADMIN, ROLE_MANAGER, ROLE_CONTRACTOR, ROLE_VIEWER]
NonEmpty = Field(min_length=1, max_length=200)
Password = Field(min_length=MIN_PASSWORD_LENGTH, max_length=128)


def _strip(value):
    value = value.strip()
    if not value:
        raise ValueError("must not be empty")
    return value


# ---------------- משתמשים והתחברות ----------------

class LoginRequest(BaseModel):
    username: str
    password: str


class UserOut(BaseModel):
    username: str
    role: Role
    must_change_password: bool
    is_active: bool


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Password


class UserCreate(BaseModel):
    username: str = NonEmpty
    password: str = Password
    role: Role
    _clean = field_validator("username")(_strip)


class UserUpdate(BaseModel):
    role: Optional[Role] = None
    is_active: Optional[bool] = None
    new_password: Optional[str] = Field(default=None, min_length=MIN_PASSWORD_LENGTH, max_length=128)  # איפוס סיסמה ע"י מנהל - המשתמש יחויב להחליף בכניסה הבאה


# ---------------- פרויקטים ----------------

class ProjectCreate(BaseModel):
    """אזור עבודה חדש - מספיק שם. תקציב ושותפים אפשר להוסיף אחר כך."""
    name: str = NonEmpty
    initial_budget: float = Field(default=0, ge=0)
    members: List[str] = []
    template: Optional[str] = None   # למשל "road" - יוצר את שלבי הצ'קליסט מתבנית
    _clean = field_validator("name")(_strip)


class ProjectUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    initial_budget: Optional[float] = Field(default=None, ge=0)
    members: Optional[List[str]] = None


Money = Field(default=None, ge=0, le=10_000_000_000)


class TaskCreate(BaseModel):
    title: str = NonEmpty
    parent_id: Optional[str] = None             # ריק = שלב ראשי
    assigned_to: Optional[str] = None           # אחראי פנימי (משתמש שותף)
    performer_type: Performer = PERFORMER_INTERNAL
    contractor_id: Optional[int] = None         # חובה כשהמבצע חיצוני
    priority: int = Field(default=3, ge=1, le=5)
    depends_on: List[str] = Field(default=[], max_length=50)
    _clean = field_validator("title")(_strip)


class TaskPatch(BaseModel):
    """עדכון משימה - משתנים רק השדות שנשלחו (שדה שנשלח כ-null מתאפס, למשל אחראי)."""
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    assigned_to: Optional[str] = None
    performer_type: Optional[Performer] = None
    contractor_id: Optional[int] = None
    priority: Optional[int] = Field(default=None, ge=1, le=5)
    status: Optional[Status] = None
    status_note: Optional[str] = Field(default=None, max_length=2000)
    actual_cost: Optional[float] = Money
    # התחלה לפני שהתלויות הושלמו - רק מנהל, ורק עם סיבה שנרשמת בהיסטוריה
    override_reason: Optional[str] = Field(default=None, max_length=500)

    @field_validator("title")
    @classmethod
    def _clean_title(cls, value):
        return None if value is None else _strip(value)


class TaskMove(BaseModel):
    parent_id: Optional[str] = None
    position: int = Field(ge=0)


class DependencyCreate(BaseModel):
    depends_on_id: str


class TemplateApply(BaseModel):
    template: str


class TaskBulkItem(BaseModel):
    """שורה אחת מעריכה בטבלה. רק שדות שנשלחו (ושונים מהקיים) משתנים."""
    id: str
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    assigned_to: Optional[str] = None
    priority: Optional[int] = Field(default=None, ge=1, le=5)
    status: Optional[Status] = None
    status_note: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("title")
    @classmethod
    def _clean_title(cls, value):
        return None if value is None else _strip(value)


class TaskBulkUpdate(BaseModel):
    updates: List[TaskBulkItem] = Field(min_length=1, max_length=200)


class PersonalStatusUpdate(BaseModel):
    status: PersonalStatus


class ExpenseCreate(BaseModel):
    catalog_id: str
    custom_price: Optional[float] = Field(default=None, gt=0)

    @field_validator("catalog_id")
    @classmethod
    def _known_catalog_item(cls, value):
        if value not in DEKEL_CATALOG:
            raise ValueError("unknown catalog item")
        return value


# ---------------- גורמים חיצוניים ----------------

class ContractorCreate(BaseModel):
    name: str = NonEmpty
    trade: Optional[str] = Field(default=None, max_length=100)
    phone: Optional[str] = Field(default=None, max_length=50)
    notes: Optional[str] = Field(default=None, max_length=2000)
    _clean = field_validator("name")(_strip)


class ContractorUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    trade: Optional[str] = Field(default=None, max_length=100)
    phone: Optional[str] = Field(default=None, max_length=50)
    notes: Optional[str] = Field(default=None, max_length=2000)
    is_active: Optional[bool] = None


class ContractorOut(BaseModel):
    id: int
    name: str
    trade: Optional[str]
    phone: Optional[str]
    notes: Optional[str]
    is_active: bool


# ---------------- משימות (תשובות) ----------------

class TaskOut(BaseModel):
    id: str
    title: str
    parent_id: Optional[str] = None
    position: int = 0
    assigned_to: Optional[str] = None
    performer_type: str = PERFORMER_INTERNAL
    contractor_id: Optional[int] = None
    contractor_name: Optional[str] = None
    priority: int
    status: str                       # לעלה - הסטטוס שנקבע; למשימת אב - מחושב מתתי-המשימות
    is_leaf: bool = True
    status_note: Optional[str] = None
    status_since: Optional[dt.date] = None
    actual_cost: Optional[float] = None   # מוצג רק למי שיש לו הרשאת עלויות
    depends_on: List[str] = []
    waiting_for: List[str] = []       # כותרות התלויות שעוד לא הושלמו (כולל של משימות האב)
    locked: bool = False
    path: List[str] = []              # כותרות משימות האב, מהשלב הראשי


class ChecklistNode(TaskOut):
    depth: int
    leaves: int
    done_leaves: int
    progress_pct: float
    total_cost: Optional[float] = None
    children: List["ChecklistNode"] = []


class ChecklistOut(BaseModel):
    project_id: int
    nodes: List[ChecklistNode]
    leaves: int
    done_leaves: int
    progress_pct: float
    total_cost: Optional[float] = None


class TaskHistoryItem(BaseModel):
    at: dt.datetime
    by: str
    old_status: Optional[str]
    new_status: Optional[str]
    note: Optional[str]
    cost: Optional[float] = None
    override_reason: Optional[str]


class ExpenseOut(BaseModel):
    id: int
    catalog_id: str
    title: str
    final_price: float


class FileOut(BaseModel):
    id: str
    filename: str
    uploaded_by: str
    size: Optional[int]
    work_log_id: Optional[int] = None
    view_url: str       # קישורים חתומים לזמן מוגבל - עובדים גם בלשונית דפדפן חדשה בלי טוקן
    download_url: str


class ProjectSummary(BaseModel):
    """שורה ברשימת אזורי העבודה - סכומים מחושבים במסד. משימות = עלים בצ'קליסט (בלי משימות אב)."""
    id: int
    name: str
    initial_budget: float
    members: List[str]
    spent: float                      # עלויות המשימות + הוצאות
    task_costs: float
    expenses_total: float
    remaining: float
    spent_pct: float
    tasks: int
    done: int
    open: int
    done_pct: float
    waiting: int                      # עלים שממתינים לגורם חיצוני
    files: int
    current_stage: Optional[str] = None   # השלב הראשון (לפי הסדר) שעוד לא הושלם


class ProjectDetail(ProjectSummary):
    task_list: List[TaskOut]
    expense_list: List[ExpenseOut]
    file_list: List[FileOut]


class OpenTaskOut(TaskOut):
    project_id: int
    project_name: str


class DashboardOut(BaseModel):
    projects: List[ProjectSummary]
    status_counts: dict
    open_by_assignee: dict


# ---------------- יומן אישי ----------------

class PersonalTaskCreate(BaseModel):
    title: str = NonEmpty
    priority: int = Field(ge=1, le=5)
    date: dt.date
    _clean = field_validator("title")(_strip)


class PersonalTaskOut(BaseModel):
    id: str
    title: str
    assigned_to: str
    priority: int
    status: str
    date: str


# ---------------- יומן עבודה ----------------

class CrewEntry(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    workers: int = Field(ge=0, le=MAX_WORKERS_PER_ROW)
    _clean = field_validator("name")(_strip)


class WorkLogCreate(BaseModel):
    log_date: dt.date
    weather: Optional[Literal[tuple(WEATHER_OPTIONS)]] = None
    crew: List[CrewEntry] = Field(default=[], max_length=MAX_CREW_ROWS)
    work_done: str = Field(min_length=3, max_length=4000)
    issues: Optional[str] = Field(default=None, max_length=4000)
    _clean = field_validator("work_done")(_strip)

    @field_validator("log_date")
    @classmethod
    def _not_in_future(cls, value):
        if value > dt.date.today():
            raise ValueError("log date cannot be in the future")
        return value


class WorkLogOut(BaseModel):
    id: int
    project_id: int
    log_date: dt.date
    author: str
    weather: Optional[str]
    crew: List[CrewEntry]
    total_workers: int
    work_done: str
    issues: Optional[str]
    created_at: dt.datetime
    photos: List[FileOut]
