"""בדיקות לצ'קליסט ההיררכי: עץ ותבנית, חישובים כלפי מעלה, תלויות ונעילה, גורמים חיצוניים, עלויות והיסטוריה."""
import datetime as dt

import pytest

from test_api import ADMIN, CONTRACTOR, CONTRACTOR2, MANAGER, MANAGER2

TODAY = dt.date.today().isoformat()


# =========================================================
# עזרים
# =========================================================
def new_area(client, auth, user=ADMIN, members=(CONTRACTOR,), template=None, name="כביש בדיקה"):
    body = {"name": name, "members": list(members)}
    if template:
        body["template"] = template
    res = client.post("/projects/", headers=auth(user), json=body)
    assert res.status_code == 201, res.text
    return res.json()["id"]


def checklist(client, auth, pid, user=ADMIN):
    res = client.get(f"/projects/{pid}/checklist", headers=auth(user))
    assert res.status_code == 200, res.text
    return res.json()


def flat(nodes):
    for n in nodes:
        yield n
        yield from flat(n["children"])


def by_title(data, title):
    return next(n for n in flat(data["nodes"]) if n["title"] == title)


def add(client, auth, pid, title, parent_id=None, user=ADMIN, **extra):
    res = client.post(f"/projects/{pid}/tasks/", headers=auth(user), json={"title": title, "parent_id": parent_id, **extra})
    assert res.status_code == 201, res.text
    return res.json()["id"]


def patch(client, auth, pid, tid, user=ADMIN, **body):
    return client.patch(f"/projects/{pid}/tasks/{tid}", headers=auth(user), json=body)


@pytest.fixture(scope="module")
def lighting_contractor(client, auth):
    res = client.post("/contractors/", headers=auth(MANAGER),
                      json={"name": "קבלן תאורה בדיקה", "trade": "תאורה", "phone": "050-0000000"})
    assert res.status_code == 201, res.text
    return res.json()["id"]


# =========================================================
# אזור עבודה ותבנית
# =========================================================
def test_quick_create_area_with_name_only(client, auth):
    res = client.post("/projects/", headers=auth(MANAGER), json={"name": "כביש 7"})
    assert res.status_code == 201
    body = res.json()
    assert body["initial_budget"] == 0 and body["tasks"] == 0 and MANAGER in body["members"]


def test_road_template_builds_ordered_stages_with_dependencies(client, auth):
    pid = new_area(client, auth, template="road")
    data = checklist(client, auth, pid)
    stages = data["nodes"]
    assert [s["title"] for s in stages] == ["שלב 1 – תשתיות", "שלב 2 – As-Made", "שלב 3 – עבודות המשך"]
    assert [len(s["children"]) for s in stages] == [6, 2, 3]
    assert data["leaves"] == 11 and data["done_leaves"] == 0
    infra, as_made, followup = stages
    assert infra["depends_on"] == [] and not infra["locked"]
    assert as_made["depends_on"] == [infra["id"]] and as_made["locked"]
    # תת-משימה יורשת את הנעילה של השלב שלה
    survey = as_made["children"][0]
    assert survey["locked"] and survey["waiting_for"] == ["שלב 1 – תשתיות"]
    assert survey["path"] == ["שלב 2 – As-Made"] and survey["depth"] == 2
    # סיכום אזור העבודה סופר רק עלים
    summary = next(p for p in client.get("/projects/", headers=auth(ADMIN)).json() if p["id"] == pid)
    assert summary["tasks"] == 11 and summary["open"] == 11


def test_unknown_template_rejected(client, auth):
    pid = new_area(client, auth)
    res = client.post(f"/projects/{pid}/checklist/template", headers=auth(ADMIN), json={"template": "nope"})
    assert res.status_code == 422


# =========================================================
# סטטוס מחושב והתקדמות
# =========================================================
def test_parent_status_and_progress_are_computed(client, auth):
    pid = new_area(client, auth)
    stage = add(client, auth, pid, "תשתיות")
    elec = add(client, auth, pid, "חשמל", stage)
    water = add(client, auth, pid, "מים", stage)
    assert by_title(checklist(client, auth, pid), "תשתיות")["status"] == "not_started"

    assert patch(client, auth, pid, elec, status="in_progress").status_code == 200
    node = by_title(checklist(client, auth, pid), "תשתיות")
    assert node["status"] == "in_progress" and not node["is_leaf"]

    patch(client, auth, pid, elec, status="done")
    patch(client, auth, pid, water, status="waiting_external", status_note="ממתינים לתאגיד")
    node = by_title(checklist(client, auth, pid), "תשתיות")
    assert node["status"] == "waiting_external" and node["done_leaves"] == 1 and node["progress_pct"] == 50

    patch(client, auth, pid, water, status="done")
    data = checklist(client, auth, pid)
    assert by_title(data, "תשתיות")["status"] == "done" and data["progress_pct"] == 100

    # סטטוס של משימת אב לא משנים ידנית, אבל הערה - כן
    assert patch(client, auth, pid, stage, status="not_started").status_code == 422
    assert patch(client, auth, pid, stage, status_note="נמסר לפיקוח").status_code == 200
    assert by_title(checklist(client, auth, pid), "תשתיות")["status_note"] == "נמסר לפיקוח"


# =========================================================
# תלויות ונעילה
# =========================================================
def test_locked_task_cannot_start_until_prerequisite_done(client, auth):
    pid = new_area(client, auth, members=[CONTRACTOR])
    infra = add(client, auth, pid, "תשתיות")
    pipe = add(client, auth, pid, "צנרת", infra)
    as_made = add(client, auth, pid, "As-Made", depends_on=[infra])
    survey = add(client, auth, pid, "מדידה", as_made, assigned_to=CONTRACTOR)

    res = patch(client, auth, pid, survey, user=CONTRACTOR, status="in_progress")
    assert res.status_code == 409 and "תשתיות" in res.json()["detail"]
    # קבלן לא יכול לעקוף גם עם סיבה; מנהל יכול - והעקיפה נרשמת
    assert patch(client, auth, pid, survey, user=CONTRACTOR, status="in_progress",
                 override_reason="דחוף").status_code == 409
    assert patch(client, auth, pid, survey, user=MANAGER2, status="in_progress").status_code == 404  # לא שותף
    ok = patch(client, auth, pid, survey, status="in_progress", override_reason="המודד זמין רק היום")
    assert ok.status_code == 200
    history = client.get(f"/projects/{pid}/tasks/{survey}/history", headers=auth(ADMIN)).json()
    assert history[0]["override_reason"] == "המודד זמין רק היום" and history[0]["new_status"] == "in_progress"

    # כשהתשתיות הושלמו - הנעילה משתחררת
    patch(client, auth, pid, pipe, status="done")
    node = by_title(checklist(client, auth, pid), "מדידה")
    assert not node["locked"] and node["waiting_for"] == []


def test_dependency_validation(client, auth):
    pid = new_area(client, auth)
    a = add(client, auth, pid, "A")
    a1 = add(client, auth, pid, "A1", a)
    b = add(client, auth, pid, "B", depends_on=[a])
    other = new_area(client, auth, name="אזור אחר")
    x = add(client, auth, other, "X")

    def dep(task_id, on):
        return client.post(f"/projects/{pid}/tasks/{task_id}/dependencies", headers=auth(ADMIN),
                           json={"depends_on_id": on})

    assert dep(a, a).status_code == 422                     # על עצמה
    assert dep(a, b).status_code == 422                     # מעגל: B כבר מחכה ל-A
    assert dep(a1, b).status_code == 422                    # מעגל דרך תת-משימה (A1 יורשת... B מחכה ל-A שכולל את A1)
    assert dep(a1, a).status_code == 422                    # תלות במשימת האב
    assert dep(b, x).status_code == 422                     # מפרויקט אחר
    assert dep(b, a).status_code == 422                     # כבר קיימת
    assert dep(b, a1).status_code == 201
    assert client.delete(f"/projects/{pid}/tasks/{b}/dependencies/{a1}", headers=auth(ADMIN)).status_code == 204
    assert client.delete(f"/projects/{pid}/tasks/{b}/dependencies/{a1}", headers=auth(ADMIN)).status_code == 404
    assert client.post(f"/projects/{pid}/tasks/{b}/dependencies", headers=auth(CONTRACTOR),
                       json={"depends_on_id": a1}).status_code == 403


# =========================================================
# מבנה: עומק והזזה
# =========================================================
def test_depth_limit_and_moves(client, auth):
    pid = new_area(client, auth)
    s1 = add(client, auth, pid, "שלב 1")
    s2 = add(client, auth, pid, "שלב 2")
    t = add(client, auth, pid, "משימה", s1)
    sub = add(client, auth, pid, "תת", t)
    assert client.post(f"/projects/{pid}/tasks/", headers=auth(ADMIN),
                       json={"title": "רמה 4", "parent_id": sub}).status_code == 422

    def move(task_id, parent_id, position=0):
        return client.post(f"/projects/{pid}/tasks/{task_id}/move", headers=auth(ADMIN),
                           json={"parent_id": parent_id, "position": position})

    assert move(s1, sub).status_code == 422                 # לתוך עצמו
    assert move(t, sub).status_code == 422                  # לתוך תת-משימה שלו
    assert move(s2, sub).status_code == 422                 # עמוק מדי
    assert move(t, s2).status_code == 200                   # משימה עוברת לשלב 2, עם תת-המשימה שלה
    data = checklist(client, auth, pid)
    assert [c["title"] for c in by_title(data, "שלב 2")["children"]] == ["משימה"]
    assert by_title(data, "תת")["path"] == ["שלב 2", "משימה"]
    assert move(s2, None, 0).status_code == 200             # סידור מחדש של השלבים
    assert [n["title"] for n in checklist(client, auth, pid)["nodes"]] == ["שלב 2", "שלב 1"]


def test_delete_stage_removes_subtree(client, auth):
    pid = new_area(client, auth, template="road")
    data = checklist(client, auth, pid)
    infra = data["nodes"][0]["id"]
    assert client.delete(f"/projects/{pid}/tasks/{infra}", headers=auth(ADMIN)).status_code == 204
    data = checklist(client, auth, pid)
    assert [n["title"] for n in data["nodes"]] == ["שלב 2 – As-Made", "שלב 3 – עבודות המשך"]
    assert data["leaves"] == 5
    assert data["nodes"][0]["depends_on"] == [] and not data["nodes"][0]["locked"]   # התלות נמחקה יחד עם השלב
    assert client.delete(f"/projects/{pid}", headers=auth(ADMIN)).status_code == 204  # מחיקת אזור עם עץ


# =========================================================
# גורם מבצע וספר גורמים
# =========================================================
def test_performers(client, auth, lighting_contractor):
    pid = new_area(client, auth, members=[CONTRACTOR])
    res = client.post(f"/projects/{pid}/tasks/", headers=auth(ADMIN),
                      json={"title": "תאורה", "performer_type": "external"})
    assert res.status_code == 422                           # חיצוני בלי קבלן
    ext = add(client, auth, pid, "תאורה", performer_type="external", contractor_id=lighting_contractor)
    node = by_title(checklist(client, auth, pid), "תאורה")
    assert node["performer_type"] == "external" and node["contractor_name"] == "קבלן תאורה בדיקה"
    # מעבר לצוות פנימי מנקה את הקבלן
    assert patch(client, auth, pid, ext, performer_type="internal", assigned_to=CONTRACTOR).status_code == 200
    node = by_title(checklist(client, auth, pid), "תאורה")
    assert node["contractor_id"] is None and node["assigned_to"] == CONTRACTOR
    assert patch(client, auth, pid, ext, assigned_to=MANAGER2).status_code == 422      # לא שותף
    assert patch(client, auth, pid, ext, user=CONTRACTOR, title="שינוי").status_code == 403


def test_contractor_directory(client, auth, lighting_contractor):
    assert client.post("/contractors/", headers=auth(CONTRACTOR), json={"name": "x"}).status_code == 403
    assert client.post("/contractors/", headers=auth(ADMIN), json={"name": "קבלן תאורה בדיקה"}).status_code == 409
    surveyor = client.post("/contractors/", headers=auth(ADMIN), json={"name": "מודד בדיקה", "trade": "מדידות"}).json()
    names = [c["name"] for c in client.get("/contractors/", headers=auth(CONTRACTOR)).json()]
    assert "מודד בדיקה" in names
    assert client.patch(f"/contractors/{surveyor['id']}", headers=auth(ADMIN), json={"is_active": False}).status_code == 200
    assert "מודד בדיקה" not in [c["name"] for c in client.get("/contractors/", headers=auth(ADMIN)).json()]
    # גורם מושבת לא נבחר למשימה חדשה
    pid = new_area(client, auth)
    assert client.post(f"/projects/{pid}/tasks/", headers=auth(ADMIN),
                       json={"title": "מדידה", "performer_type": "external",
                             "contractor_id": surveyor["id"]}).status_code == 422


# =========================================================
# עלויות
# =========================================================
def test_costs_rollup_and_visibility(client, auth):
    pid = new_area(client, auth, members=[CONTRACTOR])
    stage = add(client, auth, pid, "תשתיות")
    elec = add(client, auth, pid, "חשמל", stage, assigned_to=CONTRACTOR)
    water = add(client, auth, pid, "מים", stage)
    assert patch(client, auth, pid, elec, actual_cost=12500.5).status_code == 200
    assert patch(client, auth, pid, water, actual_cost=7000).status_code == 200
    assert patch(client, auth, pid, stage, actual_cost=1000).status_code == 200   # למשל פיקוח על כל השלב
    assert patch(client, auth, pid, water, actual_cost=-5).status_code == 422

    data = checklist(client, auth, pid)
    assert by_title(data, "תשתיות")["total_cost"] == 20500.5 and data["total_cost"] == 20500.5
    summary = next(p for p in client.get("/projects/", headers=auth(ADMIN)).json() if p["id"] == pid)
    assert summary["task_costs"] == 20500.5 and summary["spent"] == 20500.5

    # קבלן לא רואה ולא מעדכן עלויות - גם לא בהיסטוריה
    contractor_view = checklist(client, auth, pid, user=CONTRACTOR)
    assert contractor_view["total_cost"] is None
    assert all(n["actual_cost"] is None and n["total_cost"] is None for n in flat(contractor_view["nodes"]))
    assert patch(client, auth, pid, elec, user=CONTRACTOR, actual_cost=1).status_code == 403
    assert client.get(f"/projects/{pid}/tasks/{elec}/history", headers=auth(CONTRACTOR)).json() == []
    admin_history = client.get(f"/projects/{pid}/tasks/{elec}/history", headers=auth(ADMIN)).json()
    assert admin_history[0]["cost"] == 12500.5

    # ניקוי עלות
    assert patch(client, auth, pid, stage, actual_cost=None).status_code == 200
    assert checklist(client, auth, pid)["total_cost"] == 19500.5


# =========================================================
# הערות סטטוס, היסטוריה ומשימות פתוחות
# =========================================================
def test_status_note_history_and_open_tasks(client, auth):
    pid = new_area(client, auth, members=[CONTRACTOR], name="כביש פתוחות")
    stage = add(client, auth, pid, "שלב 1")
    leaf = add(client, auth, pid, "תאורה", stage, assigned_to=CONTRACTOR)
    later = add(client, auth, pid, "אבני שפה", depends_on=[stage], assigned_to=CONTRACTOR)
    h = CONTRACTOR
    assert patch(client, auth, pid, leaf, user=h, status="waiting_external", status_note="קבלן תאורה יגיע ביום ג'").status_code == 200
    assert patch(client, auth, pid, leaf, user=h, status_note="נדחה ליום ה'").status_code == 200   # רק הערה
    node = by_title(checklist(client, auth, pid), "תאורה")
    assert node["status"] == "waiting_external" and node["status_note"] == "נדחה ליום ה'" and node["status_since"] == TODAY
    history = client.get(f"/projects/{pid}/tasks/{leaf}/history", headers=auth(ADMIN)).json()
    assert [h["note"] for h in history] == ["נדחה ליום ה'", "קבלן תאורה יגיע ביום ג'"]
    assert history[1]["old_status"] == "not_started" and history[1]["new_status"] == "waiting_external"

    open_tasks = {t["title"]: t for t in client.get("/tasks/open", headers=auth(CONTRACTOR)).json()
                  if t["project_id"] == pid}
    assert set(open_tasks) == {"תאורה", "אבני שפה"}          # עלים בלבד - בלי "שלב 1"
    assert open_tasks["תאורה"]["path"] == ["שלב 1"]
    assert open_tasks["אבני שפה"]["locked"] and open_tasks["אבני שפה"]["waiting_for"] == ["שלב 1"]


def test_summary_shows_current_stage(client, auth):
    pid = new_area(client, auth, template="road", name="כביש שלב נוכחי")
    summary = lambda: next(p for p in client.get("/projects/", headers=auth(ADMIN)).json() if p["id"] == pid)
    assert summary()["current_stage"] == "שלב 1 – תשתיות"
    infra = checklist(client, auth, pid)["nodes"][0]
    for leaf in infra["children"]:
        patch(client, auth, pid, leaf["id"], status="done")
    assert summary()["current_stage"] == "שלב 2 – As-Made"
