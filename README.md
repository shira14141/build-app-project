# 🏗️ Build App: Construction Management System

A full-stack web application for managing construction projects: budgets, expenses, tasks and project documents in one place. The interface is in Hebrew.

## 🚀 Live Demo
[Open the live application](https://build-app-project-jfgr28nh4qecpww7krlkgq.streamlit.app/#build-app\docs)

**🔑 Demo access** (demo users):
* **Username:** יוסי הקבלן
* **Password:** 1234

## ✨ Key Features
* **Budget tracking:** set a project budget, log expenses (with pricing logic based on the Dekel catalog) and see the remaining budget in real time.
* **Task management:** project tasks and personal tasks with status updates, plus task-status charts.
* **Document management:** upload, view and download project files such as blueprints and contracts.
* **User views:** each demo user sees the system from their own role (contractor, architect, site supervisor and so on).

<img width="1902" height="1013" alt="image" src="https://github.com/user-attachments/assets/22c506e8-c280-4e33-adac-0646ef15fe8e" />

<img width="1860" height="1003" alt="image" src="https://github.com/user-attachments/assets/066ec4a3-a408-404c-8775-82194d2dca48" />
<img width="1507" height="863" alt="image" src="https://github.com/user-attachments/assets/74128181-d0b8-46c3-9708-55f0bb4e5937" />

## 🛠️ Tech Stack
| Layer | Technologies |
|---|---|
| Frontend | Streamlit, Plotly, pandas |
| Backend | FastAPI (REST API), Pydantic |
| Database | PostgreSQL (Neon) via SQLAlchemy; SQLite for local development |
| Deployment | Render (API), Streamlit Cloud (frontend) |

## 🧱 Architecture
```
Streamlit frontend (frontend.py)  ──HTTP──►  FastAPI backend (main.py)  ──SQLAlchemy──►  PostgreSQL
```
Main API resources: `/login/`, `/projects/` (with `/tasks/`, `/expenses/`, `/files/`, `/budget`), `/files/{id}/view|download`, `/personal_tasks/`.

## 💻 Run locally
```bash
git clone https://github.com/shira14141/build-app-project.git
cd build-app-project
pip install -r requirements.txt

# 1. start the API (uses a local SQLite file unless DATABASE_URL is set)
uvicorn main:app --reload

# 2. in a second terminal, start the frontend against the local API
API_URL=http://localhost:8000 streamlit run frontend.py
```

### Environment variables
| Variable | Used by | Description |
|---|---|---|
| `DATABASE_URL` | backend | PostgreSQL connection string. Defaults to a local SQLite file. |
| `API_URL` | frontend | Backend address. Defaults to the deployed API on Render. |

## 📌 Notes
Demo users and passwords are defined in the code for the public demo. A production version would store users in the database with hashed passwords and token-based authentication.
