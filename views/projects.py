"""דף אזורי העבודה (פרויקטים).

בלי פרמטר בכתובת: כל אזורי העבודה שהמשתמש רשאי לראות - ככרטיסים או בטבלה, עם חיפוש וסינון.
עם ?id=<מזהה>: דף אזור עבודה בודד, עם הצ'קליסט (אפשר לשמור אותו כסימנייה או לשלוח קישור).
הכפתורים מוצגים לפי ההרשאות של המשתמש; השרת בודק את ההרשאות שוב בכל פעולה.
"""
import pandas as pd
import streamlit as st

import api
import checklist_ui
import ui
import worklog_ui
from constants import (PERM_MANAGE_COSTS, PERM_WRITE_WORK_LOG, DEKEL_CATALOG, PERM_CREATE_PROJECT, PERM_DELETE_ANY_FILE, PERM_DELETE_PROJECT,
                       PERM_EDIT_PROJECT, PERM_MANAGE_BUDGET, PERM_MANAGE_TASKS, PERM_UPLOAD_FILES, STATUS_WAITING, STATUS_DONE,
                       STATUS_IN_PROGRESS, STATUS_LABELS, STATUS_NOT_STARTED, STATUSES)

SECTION_TASKS, SECTION_TEAM, SECTION_LOG, SECTION_BUDGET, SECTION_FILES, SECTION_SETTINGS = (
    "📋 צ'קליסט", "👷 צוות", "📝 יומן", "💰 תקציב", "📂 קבצים", "⚙️ הגדרות")
FILTER_ALL, FILTER_RISK, FILTER_BLOCKED, FILTER_OPEN = "הכל", "בסיכון", "ממתין לגורם חיצוני", "עם משימות פתוחות"


def open_project(project_id):
    st.query_params["id"] = str(project_id)


def close_project():
    st.query_params.pop("id", None)


def active_usernames():
    users, error = ui.load(api.get_users)
    if error:
        st.error(f"לא ניתן לטעון את רשימת המשתמשים: {error}")
        return []
    return [u["username"] for u in users if u["is_active"]]


# =========================================================
# אזורי העבודה
# =========================================================
VIEW_CARDS, VIEW_TABLE = "🗂️ כרטיסים", "📊 טבלה"


def render_create_form():
    """אזור עבודה חדש: מספיק שם. אפשר להתחיל מתבנית 'כביש סטנדרטי' (3 שלבים עם תלויות)."""
    with st.expander("➕ אזור עבודה חדש"):
        with st.form("new_project_form", clear_on_submit=True):
            name = st.text_input("שם האזור", placeholder="למשל: כביש 5")
            use_template = st.toggle("להתחיל מצ'קליסט 'כביש סטנדרטי' (תשתיות ← As-Made ← עבודות המשך)", value=True)
            with st.expander("פרטים נוספים (אפשר גם אחר כך)"):
                budget = st.number_input("תקציב", min_value=0.0, step=1000.0)
                members = st.multiselect("שותפי עבודה",
                                         options=[u for u in active_usernames() if u != ui.current_user()],
                                         help="רק שותפים יראו את האזור. אתה מצורף אוטומטית.")
            if st.form_submit_button("צור אזור עבודה", type="primary"):
                if not name.strip():
                    st.warning("יש למלא שם לאזור העבודה.")
                    return
                created, error = ui.load(api.create_project, name.strip(), budget, members,
                                         "road" if use_template else None)
                if error:
                    st.error(error)
                    return
                ui.flash("success", f"אזור העבודה '{name.strip()}' נוצר.")
                open_project(created["id"])
                st.rerun()


def area_matches(p, search, status_filter, only_mine):
    risk = ui.project_risk(p)
    if search and search not in p["name"] and not any(search in m for m in p["members"]):
        return False
    if only_mine and ui.current_user() not in p["members"]:
        return False
    if status_filter == FILTER_RISK and not risk:
        return False
    if status_filter == FILTER_OPEN and not p["open"]:
        return False
    if status_filter == FILTER_BLOCKED and not p["waiting"]:
        return False
    return True


def render_area_card(p):
    with st.container(border=True):
        st.markdown(f"#### 🛣️ {p['name']}")
        if p["tasks"]:
            st.progress(p["done_pct"] / 100, text=f"{p['done']}/{p['tasks']} משימות הושלמו")
        else:
            st.caption("אין עדיין צ'קליסט")
        if p.get("current_stage"):
            st.caption(f"📍 שלב נוכחי: {p['current_stage']}")
        elif p["tasks"]:
            st.caption("✅ כל השלבים הושלמו")
        with st.container(horizontal=True):
            if p["waiting"]:
                st.badge(f"{p['waiting']} ממתינים לגורם חיצוני", icon="⏳", color="orange")
            risk = ui.project_risk(p)
            if risk:
                st.badge("חריגה בתקציב" if risk[0] == "warn" else "בסיכון", icon="🚨", color="red")
            if ui.can(PERM_MANAGE_COSTS) and (p["spent"] or p["initial_budget"]):
                budget = f" מתוך {ui.money(p['initial_budget'])}" if p["initial_budget"] else ""
                st.badge(f"{ui.money(p['spent'])}{budget}", icon="💰", color="gray")
        st.button("פתח", key=f"open_area_{p['id']}", on_click=open_project, args=(p["id"],),
                  use_container_width=True)


def render_area_table(areas):
    rows = [{
        "שם": p["name"], "שלב נוכחי": p.get("current_stage") or "—", "התקדמות": p["done_pct"],
        "משימות פתוחות": p["open"], "ממתינות": p["waiting"], "ניצול": p["spent_pct"],
        "תקציב": p["initial_budget"], "הוצאות": p["spent"], "שותפים": ", ".join(p["members"]), "id": p["id"],
    } for p in areas]
    event = st.dataframe(
        pd.DataFrame(rows), hide_index=True, on_select="rerun", selection_mode="single-row", key="projects_table",
        column_config={
            "id": st.column_config.NumberColumn("מזהה", width="small"),
            "משימות פתוחות": st.column_config.NumberColumn("פתוחות", width="small"),
            "ממתינות": st.column_config.NumberColumn("⏳", width="small", help="משימות שממתינות לגורם חיצוני"),
            "תקציב": st.column_config.NumberColumn("תקציב (₪)", format="localized"),
            "הוצאות": st.column_config.NumberColumn("הוצאות (₪)", format="localized"),
            "ניצול": st.column_config.ProgressColumn("ניצול תקציב", format="%.0f%%", min_value=0, max_value=100),
            "התקדמות": st.column_config.ProgressColumn("משימות שהושלמו", format="%.0f%%", min_value=0,
                                                       max_value=100),
        },
        column_order=None if ui.can(PERM_MANAGE_COSTS) else
        ["שם", "שלב נוכחי", "התקדמות", "משימות פתוחות", "ממתינות", "שותפים"],
    )
    if event.selection.rows:
        open_project(rows[event.selection.rows[0]]["id"])
        st.rerun()


def render_list():
    st.title("🛣️ אזורי עבודה")
    if ui.can(PERM_CREATE_PROJECT):
        render_create_form()

    projects, error = ui.load(api.get_projects)
    if error:
        st.error(f"לא ניתן לטעון את אזורי העבודה: {error}")
        return
    if not projects:
        st.info("אין עדיין אזורי עבודה שאתה שותף בהם.")
        return

    f1, f2, f3 = st.columns([2, 2, 1], vertical_alignment="bottom")
    search = f1.text_input("🔍 חיפוש לפי שם או שותף", key="projects_search")
    status_filter = f2.segmented_control("סינון", [FILTER_ALL, FILTER_RISK, FILTER_BLOCKED, FILTER_OPEN],
                                         default=FILTER_ALL, key="projects_filter") or FILTER_ALL
    only_mine = f3.toggle("רק שלי", key="projects_only_mine")
    areas = [p for p in projects if area_matches(p, search, status_filter, only_mine)]

    v1, v2 = st.columns([3, 1], vertical_alignment="center")
    v1.caption(f"מוצגים {len(areas)} מתוך {len(projects)} אזורי עבודה")
    view = v2.segmented_control("תצוגה", [VIEW_CARDS, VIEW_TABLE], default=VIEW_CARDS, key="areas_view",
                                label_visibility="collapsed") or VIEW_CARDS
    if not areas:
        st.info("אין אזורי עבודה שמתאימים לסינון.")
        return
    if view == VIEW_TABLE:
        render_area_table(areas)
        return
    # 3 כרטיסים בשורה במחשב; בטלפון העמודות נערמות - כרטיס אחד בשורה
    for i in range(0, len(areas), 3):
        for column, area in zip(st.columns(3), areas[i:i + 3]):
            with column:
                render_area_card(area)


# =========================================================
# דף פרויקט בודד
# =========================================================
def render_tasks(proj):
    """הצ'קליסט ההיררכי (checklist_ui). למנהלים - גם עריכה מרוכזת בטבלה של כל המשימות (עלים)."""
    leaves = [t for t in proj["task_list"] if t.get("is_leaf", True)]
    if ui.can(PERM_MANAGE_TASKS) and leaves and st.toggle(
            "📊 עריכה בטבלה", key=f"table_mode_{proj['id']}",
            help="עריכה מרוכזת של כמה משימות בבת אחת - נוח במשרד. בטלפון עדיף הצ'קליסט."):
        render_tasks_table(proj, sorted(leaves, key=lambda t: (t["path"], t["position"])))
        return
    checklist_ui.render(proj)


def render_tasks_table(proj, tasks):
    """עריכה מרוכזת ב-st.data_editor: משנים כמה תאים ושומרים פעם אחת. השרת שומר הכל או כלום."""
    pid = proj["id"]
    version = st.session_state.get(f"table_version_{pid}", 0)  # מתחלף אחרי שמירה - הטבלה נטענת מחדש מהשרת
    with st.form(f"tasks_table_{pid}_{version}"):
        edited = st.data_editor(
            ui.tasks_to_table(tasks), key=f"tasks_editor_{pid}_{version}", hide_index=True,
            use_container_width=True, num_rows="fixed", column_order=ui.TABLE_COLUMNS,
            column_config={
                ui.COL_TITLE: st.column_config.TextColumn(required=True, max_chars=200, width="large"),
                ui.COL_ASSIGNEE: st.column_config.SelectboxColumn(options=proj["members"], required=True),
                ui.COL_PRIORITY: st.column_config.NumberColumn(min_value=1, max_value=5, step=1, format="%d",
                                                               width="small", required=True),
                ui.COL_STATUS: st.column_config.SelectboxColumn(options=[STATUS_LABELS[s] for s in STATUSES],
                                                                required=True),
                ui.COL_REASON: st.column_config.TextColumn(max_chars=2000, help="מה המצב מול הגורם האחראי"),
            })
        submitted = st.form_submit_button("💾 שמירת השינויים", type="primary")
    if not submitted:
        return
    updates, errors = ui.diff_task_table(tasks, edited.to_dict("records"))
    if errors:
        for message in errors:
            st.error(message)
    elif not updates:
        st.info("לא בוצעו שינויים.")
    else:
        count, error = ui.load(api.bulk_update_tasks, pid, updates)
        if error:
            st.error(f"השינויים לא נשמרו: {error}")
            return
        ui.flash("success", "משימה אחת עודכנה." if count == 1 else f"עודכנו {count} משימות.")
        st.session_state[f"table_version_{pid}"] = version + 1
        st.rerun()


def render_team(proj):
    """סטטוס קבלנים: לכל שותף - משימות לפי סטטוס, התקדמות ומתי דיווח לאחרונה ביומן."""
    logs, error = ui.load(api.get_work_logs, proj["id"])
    if error:
        st.warning(f"לא ניתן לטעון את היומן - עמודת 'דיווח אחרון' לא תוצג: {error}")
        logs = []
    rows = ui.contractor_status(proj["members"], proj["task_list"], logs)
    if not rows:
        st.info("אין שותפים בפרויקט. אפשר לצרף אותם באזור ההגדרות.")
        return
    blocked_people = [r["name"] for r in rows if r[STATUS_WAITING]]
    if blocked_people:
        st.warning(f"⏳ יש משימות שממתינות לגורם חיצוני אצל: {', '.join(blocked_people)}")
    st.dataframe(pd.DataFrame([{
        "שם": r["name"],
        "⏳ ממתינות": r[STATUS_WAITING],
        "📋 פתוחות": r[STATUS_NOT_STARTED] + r[STATUS_IN_PROGRESS],
        "דיווח אחרון": ui.days_ago(r["last_report"]),
        "התקדמות": r["done_pct"],
        "🔨 בביצוע": r[STATUS_IN_PROGRESS],
        "✅ הושלמו": r[STATUS_DONE],
    } for r in rows]), hide_index=True, use_container_width=True, column_config={
        "התקדמות": st.column_config.ProgressColumn(format="%.0f%%", min_value=0, max_value=100),
    })
    st.caption("'דיווח אחרון' - הדיווח האחרון ביומן העבודה שהשותף כתב או שהצוות שלו מופיע בו.")


def render_log(proj):
    if ui.can(PERM_WRITE_WORK_LOG):
        st.page_link("views/work_log.py", label="דיווח יומן עבודה לפרויקט הזה", icon="📝",
                     query_params={"id": str(proj["id"])})
    worklog_ui.render_history(proj["id"])


def render_budget(proj):
    if proj["initial_budget"] > 0:
        st.progress(min(proj["spent_pct"], 100) / 100, text=f"נוצלו {proj['spent_pct']:.0f}% מהתקציב")
    expenses = proj["expense_list"]
    if expenses:
        st.dataframe(pd.DataFrame([{"סעיף דקל": e["catalog_id"], "תיאור": e["title"], "מחיר": e["final_price"]}
                                   for e in expenses]),
                     hide_index=True, column_config={"מחיר": st.column_config.NumberColumn("מחיר (₪)",
                                                                                          format="localized")})
    else:
        st.info("לא נרשמו הוצאות בפרויקט.")

    if not ui.can(PERM_MANAGE_BUDGET):
        return
    with st.form(f"add_exp_{proj['id']}", clear_on_submit=True):
        st.markdown("**➕ הוצאה חדשה**")
        c1, c2 = st.columns(2)
        catalog_id = c1.selectbox("סעיף דקל", list(DEKEL_CATALOG),
                                  format_func=lambda x: f"{x} - {DEKEL_CATALOG[x]['title']} "
                                                        f"({ui.money(DEKEL_CATALOG[x]['default_price'])})")
        price = c2.number_input("מחיר מותאם (0 = מחיר הקטלוג)", min_value=0.0, step=50.0)
        if st.form_submit_button("הוסף הוצאה"):
            ui.submit_action(api.add_expense, proj["id"], catalog_id, price if price > 0 else None,
                             success="ההוצאה נוספה.")
    if expenses:
        with st.popover("🗑️ מחיקת הוצאה"):
            labels = {e["id"]: f"{e['title']} - {ui.money(e['final_price'])}" for e in expenses}
            expense_id = st.selectbox("איזו הוצאה למחוק?", list(labels), format_func=labels.get,
                                      key=f"del_exp_pick_{proj['id']}")
            st.button("מחק הוצאה", key=f"del_exp_{proj['id']}", on_click=ui.action,
                      args=(api.delete_expense, proj["id"], expense_id), kwargs={"success": "ההוצאה נמחקה."})


def render_files(proj):
    if not proj["file_list"]:
        st.info("אין קבצים מצורפים לפרויקט זה.")
    for f in proj["file_list"]:
        # כרטיס עם שורת כפתורים אופקית - נשבר לשורות בטלפון במקום להידחס בעמודות
        with st.container(border=True):
            st.markdown(f"📄 **{f['filename']}**  \n<small>מאת {f['uploaded_by']} · {ui.file_size(f['size'])}</small>",
                        unsafe_allow_html=True)
            with st.container(horizontal=True, vertical_alignment="center"):
                st.link_button("👁️ צפייה", api.absolute_url(f["view_url"]))
                st.link_button("⬇️ הורדה", api.absolute_url(f["download_url"]))
                if f["uploaded_by"] == ui.current_user() or ui.can(PERM_DELETE_ANY_FILE):
                    ui.delete_button(st, f"del_f_{f['id']}", api.delete_file, proj["id"], f["id"],
                                     success="הקובץ נמחק.")
                else:
                    st.caption("🔒 קריאה בלבד")

    if ui.can(PERM_UPLOAD_FILES):
        with st.form(f"add_file_{proj['id']}", clear_on_submit=True):
            uploaded = st.file_uploader("➕ הוספת קובץ (PDF, שרטוט, תמונה)")
            if st.form_submit_button("העלה קובץ"):
                if not uploaded:
                    st.warning("יש לבחור קובץ להעלאה.")
                else:
                    ui.submit_action(api.upload_file, proj["id"], uploaded.name, uploaded.getvalue(),
                                     success=f"הקובץ '{uploaded.name}' הועלה!")


def render_settings(proj):
    with st.form(f"edit_project_{proj['id']}"):
        name = st.text_input("שם הפרויקט", value=proj["name"])
        budget = st.number_input("תקציב", min_value=0.0, step=1000.0, value=float(proj["initial_budget"]))
        options = sorted(set(active_usernames()) | set(proj["members"]))
        members = st.multiselect("שותפי עבודה", options=options, default=proj["members"],
                                 help="משימות של שותף שהוסר נשארות בפרויקט.")
        if st.form_submit_button("שמור שינויים", type="primary"):
            if not name.strip():
                st.warning("יש למלא שם לפרויקט.")
            else:
                ui.submit_action(api.update_project, proj["id"], name=name.strip(), initial_budget=budget,
                                 members=members, success="הפרויקט עודכן.")

    if ui.can(PERM_DELETE_PROJECT):
        with st.popover("🚨 מחיקת הפרויקט"):
            st.write(f"למחוק את **{proj['name']}** יחד עם כל המשימות, ההוצאות והקבצים שלו? אי אפשר לבטל.")
            if st.button("כן, מחק לצמיתות", type="primary", key=f"confirm_del_{proj['id']}"):
                if ui.action(api.delete_project, proj["id"], success=f"הפרויקט '{proj['name']}' נמחק."):
                    close_project()
                st.rerun()


def render_project(project_id):
    proj, error = ui.load(api.get_project, project_id)
    if error:
        st.warning(error)
        st.button("→ חזרה לרשימה", on_click=close_project)
        return

    top_left, top_right = st.columns([5, 1], vertical_alignment="center")
    top_left.title(f"🛣️ {proj['name']}")
    top_right.button("→ כל האזורים", on_click=close_project, use_container_width=True)
    stage = f"📍 {proj['current_stage']} · " if proj.get("current_stage") else ""
    st.caption(f"{stage}שותפים: {', '.join(proj['members']) or 'אין'}")

    # תקציב ועלויות - רק למי שיש לו הרשאת עלויות (כך קבלן לא רואה כמה משלמים לאחרים)
    show_costs = ui.can(PERM_MANAGE_COSTS)
    if show_costs:
        risk = ui.project_risk(proj)
        if risk:
            st.warning(risk[1])
        ui.budget_metrics(proj)

    sections = [SECTION_TASKS, SECTION_TEAM, SECTION_LOG, *([SECTION_BUDGET] if show_costs else []), SECTION_FILES]
    if ui.can(PERM_EDIT_PROJECT) or ui.can(PERM_DELETE_PROJECT):
        sections.append(SECTION_SETTINGS)
    # בקרה עם key שומרת את הבחירה בין רענונים ומרנדרת רק את האזור שנבחר
    section = st.segmented_control("אזור", sections, default=SECTION_TASKS, key="project_section",
                                   label_visibility="collapsed")
    if section not in sections:
        section = SECTION_TASKS
    if section != SECTION_TASKS:  # בצ'קליסט ההתקדמות מוצגת בפס בראש האזור
        st.subheader(section)
    {SECTION_TASKS: render_tasks, SECTION_TEAM: render_team, SECTION_LOG: render_log, SECTION_BUDGET: render_budget,
     SECTION_FILES: render_files, SECTION_SETTINGS: render_settings}[section](proj)


# =========================================================
selected_id = st.query_params.get("id")
if selected_id is None:
    render_list()
elif not selected_id.isdigit():
    st.warning("מזהה פרויקט לא תקין.")
    st.button("→ חזרה לרשימה", on_click=close_project)
else:
    render_project(int(selected_id))
