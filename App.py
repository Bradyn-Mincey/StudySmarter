import csv
import io
import json
import os
import shutil
import sqlite3
import hashlib
import secrets
import hmac
import urllib.request
import urllib.error
from datetime import date, datetime, timedelta

from production import (
    migrate_database,
    RateLimiter,
    create_password_reset_token,
    consume_password_reset_token
)

import streamlit as st


# =========================================================
# PAGE SETUP
# =========================================================

st.set_page_config(
    page_title="StudySmarter",
    page_icon="📚",
    layout="wide"
)


# =========================================================
# FILE SETUP
# =========================================================

APP_FOLDER = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(APP_FOLDER, "studysmarter_data.json")
DATABASE_FILE = os.path.join(APP_FOLDER, "studysmarter.db")


# =========================================================
# XP SETTINGS
# =========================================================

XP_PER_LEVEL = 100

PRIORITY_XP = {
    "High": 50,
    "Medium": 30,
    "Low": 15
}


# =========================================================
# DATA FUNCTIONS
# =========================================================

def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        120000
    ).hex()
    return salt, digest


def password_matches(password, salt, expected_digest):
    _, actual_digest = password_hash(password, salt)
    return hmac.compare_digest(actual_digest, expected_digest)


def init_database():
    with sqlite3.connect(DATABASE_FILE) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_salt TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                tier TEXT NOT NULL DEFAULT 'Free',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS cards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                front TEXT NOT NULL,
                back TEXT NOT NULL,
                interval INTEGER NOT NULL DEFAULT 1,
                ease REAL NOT NULL DEFAULT 2.5,
                due_date TEXT NOT NULL,
                repetitions INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL,
                read INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                action TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )


def add_audit(username, action):
    with sqlite3.connect(DATABASE_FILE) as connection:
        connection.execute(
            "INSERT INTO audit_log (username, action, created_at) VALUES (?, ?, ?)",
            (username, action, datetime.now().isoformat())
        )


def openai_completion(prompt):
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return None, "Set OPENAI_API_KEY to enable AI requests."

    if "openai_rate_limiter" not in st.session_state:
        st.session_state.openai_rate_limiter = RateLimiter()
    limit = int(os.getenv("STUDYSMARTER_OPENAI_RATE_LIMIT", "10"))
    if not st.session_state.openai_rate_limiter.allow(
        st.session_state.get("auth_user", "anonymous"),
        limit,
        60
    ):
        return None, "OpenAI rate limit reached. Wait one minute and try again."

    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a concise, accurate study assistant."},
            {"role": "user", "content": prompt}
        ],
        "temperature": 0.4
    }).encode("utf-8")
    request = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json"
        },
        method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.loads(response.read().decode("utf-8"))
        return result["choices"][0]["message"]["content"].strip(), None
    except urllib.error.HTTPError as error:
        return None, f"OpenAI request failed: HTTP {error.code}"
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, KeyError) as error:
        return None, f"OpenAI request failed: {error}"


migrate_database()

def default_data():
    return {
        "xp": 0,
        "tasks": [],
        "study_logs": [],
        "study_plans": [],
        "preferences": {
            "language": "English",
            "high_contrast": False,
            "focus_goal_minutes": 25,
            "streak_freezes": 1,
            "in_app_notifications": True,
            "quiet_hours_start": "22:00",
            "quiet_hours_end": "07:00"
        },
        "challenges": [],
        "study_groups": [],
        "feedback": [],
        "profile": {
            "display_name": "StudySmarter Learner",
            "tier": "Free"
        }
    }


def load_data():
    if not os.path.exists(DATA_FILE):
        return default_data()

    try:
        with open(DATA_FILE, "r", encoding="utf-8") as file:
            saved_data = json.load(file)

        # Support old files that only contain a task list
        if isinstance(saved_data, list):
            saved_data = {
                "xp": 0,
                "tasks": saved_data
            }

        saved_data.setdefault("xp", 0)
        saved_data.setdefault("tasks", [])
        saved_data.setdefault("study_logs", [])
        saved_data.setdefault("study_plans", [])
        saved_data.setdefault("preferences", default_data()["preferences"])
        saved_data.setdefault("challenges", [])
        saved_data.setdefault("study_groups", [])
        saved_data.setdefault("feedback", [])
        saved_data.setdefault("profile", default_data()["profile"])

        for task in saved_data["tasks"]:
            task.setdefault("subject", "")
            task.setdefault("task", "")
            task.setdefault("notes", "")
            task.setdefault("due_date", str(date.today()))
            task.setdefault("priority", "Low")
            task.setdefault("completed", False)
            task.setdefault("xp_awarded", False)
            task.setdefault("tags", [])
            task.setdefault("recurrence", "None")
            task.setdefault("study_minutes", 0)
            task.setdefault("subtasks", [])
            task.setdefault("plan_id", None)

        # Older saved data could contain completed tasks without
        # preserving whether their XP had already been awarded.
        changed = False
        migrated_xp = 0

        for task in saved_data["tasks"]:
            if task["completed"] and not task["xp_awarded"]:
                migrated_xp += get_task_xp(task["priority"])
                task["xp_awarded"] = True
                changed = True

        if changed:
            saved_data["xp"] = int(saved_data.get("xp", 0)) + migrated_xp

            try:
                with open(DATA_FILE, "w", encoding="utf-8") as file:
                    json.dump(saved_data, file, indent=4)
            except OSError:
                pass

        return saved_data

    except (json.JSONDecodeError, OSError):
        backup_file = os.path.join(APP_FOLDER, "studysmarter_data.backup.json")
        if os.path.exists(backup_file):
            try:
                with open(backup_file, "r", encoding="utf-8") as file:
                    backup_data = json.load(file)
                if isinstance(backup_data, dict):
                    backup_data.setdefault("tasks", [])
                    backup_data.setdefault("study_logs", [])
                    backup_data.setdefault("study_plans", [])
                    backup_data.setdefault("xp", 0)
                    backup_data.setdefault("preferences", default_data()["preferences"])
                    backup_data.setdefault("challenges", [])
                    backup_data.setdefault("study_groups", [])
                    backup_data.setdefault("feedback", [])
                    backup_data.setdefault("profile", default_data()["profile"])
                    return backup_data
            except (json.JSONDecodeError, OSError):
                pass
        return default_data()


def save_data():
    saved_data = {
        "xp": int(st.session_state.xp),
        "tasks": st.session_state.tasks,
        "study_logs": st.session_state.get("study_logs", []),
        "study_plans": st.session_state.get("study_plans", []),
        "preferences": st.session_state.get("preferences", default_data()["preferences"]),
        "challenges": st.session_state.get("challenges", []),
        "study_groups": st.session_state.get("study_groups", []),
        "feedback": st.session_state.get("feedback", []),
        "profile": st.session_state.get("profile", default_data()["profile"])
    }

    try:
        backup_file = os.path.join(APP_FOLDER, "studysmarter_data.backup.json")
        if os.path.exists(DATA_FILE):
            backup_key = os.getenv("STUDYSMARTER_BACKUP_KEY")
            if backup_key:
                try:
                    from base64 import urlsafe_b64encode
                    from cryptography.fernet import Fernet

                    key = urlsafe_b64encode(hashlib.sha256(
                        backup_key.encode("utf-8")
                    ).digest())
                    with open(DATA_FILE, "rb") as file:
                        encrypted = Fernet(key).encrypt(file.read())
                    encrypted_file = backup_file + ".encrypted"
                    with open(encrypted_file, "wb") as file:
                        file.write(encrypted)
                except ImportError:
                    shutil.copy2(DATA_FILE, backup_file)
            else:
                shutil.copy2(DATA_FILE, backup_file)

        temporary_file = DATA_FILE + ".tmp"
        with open(temporary_file, "w", encoding="utf-8") as file:
            json.dump(saved_data, file, indent=4)
        os.replace(temporary_file, DATA_FILE)

    except OSError as error:
        st.error(f"Could not save your data: {error}")


def parse_tags(tag_text):
    return [
        tag.strip()
        for tag in tag_text.split(",")
        if tag.strip()
    ]


def add_recurrence(task):
    recurrence = task.get("recurrence", "None")
    if recurrence == "None":
        return

    days = {
        "Daily": 1,
        "Weekly": 7,
        "Monthly": 30
    }.get(recurrence)

    if days is None:
        return

    next_task = dict(task)
    next_task["due_date"] = str(
        convert_date(task["due_date"]) + timedelta(days=days)
    )
    next_task["completed"] = False
    next_task["xp_awarded"] = False
    st.session_state.tasks.append(next_task)


def convert_date(date_text):
    try:
        return datetime.strptime(
            date_text,
            "%Y-%m-%d"
        ).date()

    except (ValueError, TypeError):
        return date.today()


def get_priority_icon(priority):
    icons = {
        "High": "🔴",
        "Medium": "🟡",
        "Low": "🟢"
    }

    return icons.get(priority, "⚪")


def get_task_xp(priority):
    return PRIORITY_XP.get(priority, 15)


def calculate_level(total_xp):
    return (total_xp // XP_PER_LEVEL) + 1


def parse_plan_topics(topic_text):
    topics = [
        topic.strip()
        for topic in topic_text.splitlines()
        if topic.strip()
    ]
    return topics or [
        "Review core concepts",
        "Practice problems",
        "Review weak areas",
        "Complete a practice exam"
    ]


def create_study_plan(subject, exam_date, weekly_hours, topics, plan_name):
    start_date = date.today()
    days_until_exam = max(1, (exam_date - start_date).days)
    sessions_per_week = max(2, min(7, round(weekly_hours)))
    session_count = max(1, round(days_until_exam / 7 * sessions_per_week))
    session_count = min(session_count, 30)

    plan_id = f"{subject.lower().replace(' ', '-')}-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    plan = {
        "id": plan_id,
        "name": plan_name,
        "subject": subject,
        "exam_date": str(exam_date),
        "weekly_hours": weekly_hours,
        "topics": topics,
        "created_at": datetime.now().isoformat()
    }

    for session_index in range(session_count):
        progress = session_index / max(1, session_count - 1)
        offset = round(progress * max(0, days_until_exam - 1))
        due_date = start_date + timedelta(days=offset)
        topic = topics[session_index % len(topics)]

        if progress < 0.55:
            phase = "Learn"
            minutes = max(30, round(weekly_hours * 60 / sessions_per_week))
        elif progress < 0.85:
            phase = "Practice"
            minutes = max(30, round(weekly_hours * 60 / sessions_per_week))
        else:
            phase = "Review"
            minutes = max(45, round(weekly_hours * 60 / sessions_per_week))

        st.session_state.tasks.append({
            "subject": subject,
            "task": f"{phase}: {topic}",
            "notes": f"{plan_name} study session. Target {minutes} focused minutes.",
            "due_date": str(due_date),
            "priority": "High" if progress >= 0.85 else "Medium",
            "completed": False,
            "xp_awarded": False,
            "tags": ["study-plan", plan_id],
            "recurrence": "None",
            "study_minutes": 0,
            "subtasks": [
                {"text": f"Study {topic} for {minutes} minutes", "completed": False},
                {"text": "Write a short summary", "completed": False},
                {"text": "Complete one recall question", "completed": False}
            ],
            "plan_id": plan_id
        })

    st.session_state.study_plans.append(plan)


def get_study_streak():
    study_dates = set()
    for log in st.session_state.study_logs:
        try:
            study_dates.add(
                datetime.fromisoformat(log["logged_at"]).date()
            )
        except (KeyError, TypeError, ValueError):
            continue

    if not study_dates:
        return 0

    streak = 0
    current_date = date.today()
    while current_date in study_dates:
        streak += 1
        current_date -= timedelta(days=1)
    return streak


def get_weekly_study_minutes():
    totals = {
        (date.today() - timedelta(days=offset)).isoformat(): 0
        for offset in range(6, -1, -1)
    }

    for log in st.session_state.study_logs:
        try:
            log_date = datetime.fromisoformat(
                log["logged_at"]
            ).date().isoformat()
            if log_date in totals:
                totals[log_date] += int(log.get("minutes", 0))
        except (KeyError, TypeError, ValueError):
            continue

    return totals


def parse_subtasks(text):
    return [
        {"text": line.strip(), "completed": False}
        for line in text.splitlines()
        if line.strip()
    ]


def create_weekly_report():
    completed_tasks = sum(task["completed"] for task in st.session_state.tasks)
    total_minutes = sum(log.get("minutes", 0) for log in st.session_state.study_logs)
    return (
        f"# StudySmarter Weekly Report\n\n"
        f"- Learner: {st.session_state.profile['display_name']}\n"
        f"- Current XP: {st.session_state.xp}\n"
        f"- Level: {calculate_level(st.session_state.xp)}\n"
        f"- Study streak: {get_study_streak()} day(s)\n"
        f"- Completed tasks: {completed_tasks}\n"
        f"- Study sessions: {len(st.session_state.study_logs)}\n"
        f"- Study minutes: {total_minutes}\n"
    )


def create_calendar_export():
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//StudySmarter//Personal Study Plans//EN",
        "CALSCALE:GREGORIAN"
    ]
    for task in st.session_state.tasks:
        if task["completed"]:
            continue
        due = convert_date(task["due_date"])
        uid = f"task-{due}-{task['task'].lower().replace(' ', '-')}"
        uid = "".join(character for character in uid if character.isalnum() or character == "-")[:120]
        lines.extend([
            "BEGIN:VEVENT",
            f"UID:{uid}@studysmarter",
            f"DTSTART;VALUE=DATE:{due.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{(due + timedelta(days=1)).strftime('%Y%m%d')}",
            f"SUMMARY:{task['task'].replace(chr(10), ' ').replace(chr(13), ' ')}",
            f"DESCRIPTION:{task.get('notes', '').replace(chr(10), ' ').replace(chr(13), ' ')}",
            "END:VEVENT"
        ])
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines)


def create_practice_questions(source_text):
    sentences = [
        sentence.strip()
        for sentence in source_text.replace("\n", ".").split(".")
        if len(sentence.strip()) > 20
    ]
    if not sentences:
        return []
    return [
        f"What is the main idea of: \"{sentence[:180]}\"?"
        for sentence in sentences[:5]
    ]


def create_study_summary(source_text):
    sentences = [
        sentence.strip()
        for sentence in source_text.replace("\n", ".").split(".")
        if sentence.strip()
    ]
    if not sentences:
        return "Add some notes or a topic description first."
    return " ".join(sentences[:3])


def schedule_card_review(card_id, quality):
    with sqlite3.connect(DATABASE_FILE) as connection:
        card = connection.execute(
            "SELECT interval, ease, repetitions FROM cards WHERE id = ?",
            (card_id,)
        ).fetchone()
        if not card:
            return

        interval, ease, repetitions = card
        quality = max(0, min(5, quality))
        ease = max(1.3, ease + (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02)))

        if quality < 3:
            new_interval = 1
            repetitions = 0
        elif repetitions == 0:
            new_interval = 1
            repetitions = 1
        elif repetitions == 1:
            new_interval = 6
            repetitions = 2
        else:
            new_interval = max(1, round(interval * ease))
            repetitions += 1

        due_date = str(date.today() + timedelta(days=new_interval))
        connection.execute(
            "UPDATE cards SET interval = ?, ease = ?, repetitions = ?, due_date = ? WHERE id = ?",
            (new_interval, ease, repetitions, due_date, card_id)
        )


def get_adaptive_recommendations():
    recommendations = []
    overdue = [
        task for task in st.session_state.tasks
        if not task["completed"] and convert_date(task["due_date"]) < date.today()
    ]
    if overdue:
        recommendations.append(
            f"Start with {len(overdue)} overdue task(s) and reschedule them to today."
        )

    subject_minutes = {}
    for log in st.session_state.study_logs:
        subject = log.get("task", "General")
        subject_minutes[subject] = subject_minutes.get("subject", 0) + log.get("minutes", 0)

    weak_subjects = [
        task["subject"]
        for task in st.session_state.tasks
        if not task["completed"] and task["subject"]
    ]
    if weak_subjects:
        recommendations.append(
            f"Give extra recall practice to: {', '.join(sorted(set(weak_subjects))[:3])}."
        )

    remaining = sum(not task["completed"] for task in st.session_state.tasks)
    if remaining:
        daily_goal = max(25, st.session_state.preferences["focus_goal_minutes"])
        recommendations.append(
            f"Use {daily_goal}-minute focus blocks; roughly "
            f"{max(1, (remaining + 2) // 3)} blocks should cover the queue."
        )
    return recommendations


def create_csv():
    output = io.StringIO()

    writer = csv.DictWriter(
        output,
        fieldnames=[
            "subject",
            "task",
            "notes",
            "due_date",
            "priority",
            "completed",
            "tags",
            "recurrence"
        ],
        extrasaction="ignore"
    )

    writer.writeheader()
    writer.writerows(st.session_state.tasks)

    return output.getvalue()


# =========================================================
# SESSION STATE
# =========================================================

if "data_loaded" not in st.session_state:
    loaded_data = load_data()

    st.session_state.tasks = loaded_data.get("tasks", [])
    st.session_state.xp = int(loaded_data.get("xp", 0))
    st.session_state.study_logs = loaded_data.get("study_logs", [])
    st.session_state.study_plans = loaded_data.get("study_plans", [])
    st.session_state.preferences = loaded_data.get("preferences", default_data()["preferences"])
    st.session_state.challenges = loaded_data.get("challenges", [])
    st.session_state.study_groups = loaded_data.get("study_groups", [])
    st.session_state.feedback = loaded_data.get("feedback", [])
    st.session_state.profile = loaded_data.get("profile", default_data()["profile"])
    st.session_state.data_loaded = True

if "editing_index" not in st.session_state:
    st.session_state.editing_index = None

if "message" not in st.session_state:
    st.session_state.message = None

if "deleted_task" not in st.session_state:
    st.session_state.deleted_task = None

if "timer_started_at" not in st.session_state:
    st.session_state.timer_started_at = None

if "show_onboarding" not in st.session_state:
    st.session_state.show_onboarding = not st.session_state.tasks

if "study_plans" not in st.session_state:
    st.session_state.study_plans = []

if "auth_user" not in st.session_state:
    st.session_state.auth_user = None

if "last_activity_at" not in st.session_state:
    st.session_state.last_activity_at = datetime.now()
else:
    session_minutes = int(os.getenv("STUDYSMARTER_SESSION_MINUTES", "30"))
    if (
        st.session_state.auth_user
        and datetime.now() - st.session_state.last_activity_at
        > timedelta(minutes=session_minutes)
    ):
        st.session_state.auth_user = None
        st.warning("Your local session expired. Please sign in again.")
    st.session_state.last_activity_at = datetime.now()

if "adaptive_output" not in st.session_state:
    st.session_state.adaptive_output = None

if "auth_role" not in st.session_state:
    st.session_state.auth_role = "user"


# =========================================================
# TITLE
# =========================================================

st.title("📚 StudySmarter")
st.write("Complete tasks, earn XP, and level up.")

st.markdown(
    """
    <link rel="manifest" href="/manifest.webmanifest">
    <script>
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/service-worker.js").catch(() => {});
    }
    </script>
    """,
    unsafe_allow_html=True
)

st.markdown(
    """
    <style>
    div[data-testid="stMetric"] {
        background: rgba(79, 70, 229, 0.06);
        border: 1px solid rgba(79, 70, 229, 0.12);
        border-radius: 14px;
        padding: 14px;
    }
    div[data-testid="stContainer"] {
        border-radius: 14px;
    }
    </style>
    """,
    unsafe_allow_html=True
)

if st.session_state.show_onboarding:
    with st.container(border=True):
        st.subheader("👋 Welcome to StudySmarter")
        st.write(
            "Add a task, choose a due date and priority, then complete it to earn XP."
        )
        onboarding_col1, onboarding_col2 = st.columns(2)
        with onboarding_col1:
            if st.button("Add a sample task", use_container_width=True):
                st.session_state.tasks.append({
                    "subject": "Getting Started",
                    "task": "Review my first study topic",
                    "notes": "Created from the welcome tutorial.",
                    "due_date": str(date.today()),
                    "priority": "Medium",
                    "completed": False,
                    "xp_awarded": False,
                    "tags": ["welcome"],
                    "recurrence": "None",
                    "study_minutes": 0,
                    "subtasks": [
                        {"text": "Choose a topic", "completed": False},
                        {"text": "Study for 20 minutes", "completed": False}
                    ]
                })
                st.session_state.show_onboarding = False
                save_data()
                st.rerun()
        with onboarding_col2:
            if st.button("Dismiss", use_container_width=True):
                st.session_state.show_onboarding = False


# =========================================================
# NOTIFICATIONS
# =========================================================

if st.session_state.message:
    message_type = st.session_state.message["type"]
    message_text = st.session_state.message["text"]

    if message_type == "success":
        st.success(message_text)

    elif message_type == "warning":
        st.warning(message_text)

    else:
        st.info(message_text)

    st.session_state.message = None

upcoming_tasks = [
    task for task in st.session_state.tasks
    if not task["completed"]
    and convert_date(task["due_date"]) <= date.today() + timedelta(days=1)
]

if upcoming_tasks:
    overdue_count = sum(
        convert_date(task["due_date"]) < date.today()
        for task in upcoming_tasks
    )
    due_today_count = sum(
        convert_date(task["due_date"]) == date.today()
        for task in upcoming_tasks
    )
    st.info(
        f"📅 Reminders: {overdue_count} overdue, "
        f"{due_today_count} due today, "
        f"{len(upcoming_tasks) - overdue_count - due_today_count} due tomorrow."
    )
    if (
        st.session_state.auth_user
        and st.session_state.preferences["in_app_notifications"]
    ):
        with sqlite3.connect(DATABASE_FILE) as connection:
            existing = connection.execute(
                "SELECT id FROM notifications "
                "WHERE username = ? AND title = 'Study reminder' "
                "AND substr(created_at, 1, 10) = ?",
                (
                    st.session_state.auth_user,
                    str(date.today())
                )
            ).fetchone()
        if not existing:
            with sqlite3.connect(DATABASE_FILE) as connection:
                connection.execute(
                    "INSERT INTO notifications "
                    "(username, title, message, created_at, read) "
                    "VALUES (?, 'Study reminder', ?, ?, 0)",
                    (
                        st.session_state.auth_user,
                        f"{len(upcoming_tasks)} task(s) need attention.",
                        datetime.now().isoformat()
                    )
                )


# =========================================================
# XP DASHBOARD
# =========================================================

current_level = calculate_level(st.session_state.xp)
current_level_xp = st.session_state.xp % XP_PER_LEVEL
xp_until_next_level = XP_PER_LEVEL - current_level_xp

st.header("🏆 Level and Experience")

xp_col1, xp_col2, xp_col3 = st.columns(3)

xp_col1.metric(
    "Current Level",
    current_level
)

xp_col2.metric(
    "Total XP",
    st.session_state.xp
)

xp_col3.metric(
    "XP Until Next Level",
    xp_until_next_level
)

st.progress(current_level_xp / XP_PER_LEVEL)

st.write(
    f"{current_level_xp}/{XP_PER_LEVEL} XP "
    f"toward Level {current_level + 1}"
)

st.caption(f"🔥 Current study streak: {get_study_streak()} day(s)")


# =========================================================
# TASK DASHBOARD
# =========================================================

total_tasks = len(st.session_state.tasks)

completed_tasks = sum(
    1
    for task in st.session_state.tasks
    if task["completed"]
)

remaining_tasks = total_tasks - completed_tasks

completion_percentage = (
    completed_tasks / total_tasks
    if total_tasks > 0
    else 0
)

st.header("📊 Task Dashboard")

dashboard_col1, dashboard_col2, dashboard_col3, dashboard_col4 = (
    st.columns(4)
)

dashboard_col1.metric("Total Tasks", total_tasks)
dashboard_col2.metric("Completed", completed_tasks)
dashboard_col3.metric("Remaining", remaining_tasks)
dashboard_col4.metric(
    "Completion",
    f"{completion_percentage * 100:.0f}%"
)

st.progress(completion_percentage)

today_tasks = [
    task for task in st.session_state.tasks
    if not task["completed"]
    and convert_date(task["due_date"]) <= date.today()
]

st.subheader("📌 Today")
if today_tasks:
    for task in today_tasks[:5]:
        due_label = (
            "Overdue"
            if convert_date(task["due_date"]) < date.today()
            else "Due today"
        )
        st.write(
            f"{get_priority_icon(task['priority'])} "
            f"**{task['task']}** — {due_label}"
        )
else:
    st.success("No tasks due today. Nice work!")

weekly_minutes = get_weekly_study_minutes()
st.subheader("📈 Weekly Study Minutes")
st.bar_chart(weekly_minutes)

st.divider()
st.header("🗓 Personal Study Plans")

with st.expander("Create a new exam study plan", expanded=not st.session_state.study_plans):
    plan_col1, plan_col2 = st.columns(2)
    with plan_col1:
        plan_name = st.text_input("Plan name", placeholder="Final Exam Preparation")
        plan_subject = st.text_input("Subject", placeholder="Calculus")
        exam_date = st.date_input(
            "Exam date",
            value=date.today() + timedelta(days=30),
            min_value=date.today()
        )
    with plan_col2:
        weekly_hours = st.slider(
            "Study hours per week",
            min_value=1,
            max_value=40,
            value=7
        )
        plan_topics = st.text_area(
            "Topics",
            placeholder="Limits\nDerivatives\nIntegrals",
            help="Enter one topic per line."
        )

    if st.button("Generate Study Plan", type="primary", use_container_width=True):
        if not plan_name.strip():
            st.error("Please enter a plan name.")
        elif not plan_subject.strip():
            st.error("Please enter a subject.")
        else:
            topics = parse_plan_topics(plan_topics)
            create_study_plan(
                plan_subject.strip(),
                exam_date,
                weekly_hours,
                topics,
                plan_name.strip()
            )
            save_data()
            st.session_state.message = {
                "type": "success",
                "text": f"Created {plan_name.strip()} with scheduled study sessions."
            }
            st.rerun()

if st.session_state.study_plans:
    st.subheader("Your plans")
    for plan in reversed(st.session_state.study_plans):
        plan_tasks = [
            task for task in st.session_state.tasks
            if task.get("plan_id") == plan["id"]
        ]
        completed = sum(task["completed"] for task in plan_tasks)
        total = len(plan_tasks)
        progress = completed / total if total else 0
        exam_date = convert_date(plan["exam_date"])
        days_remaining = max(0, (exam_date - date.today()).days)

        with st.container(border=True):
            plan_head1, plan_head2 = st.columns([4, 1])
            with plan_head1:
                st.subheader(plan["name"])
                st.write(
                    f"**{plan['subject']}** · "
                    f"{days_remaining} day(s) until exam · "
                    f"{plan['weekly_hours']} hours/week"
                )
            with plan_head2:
                st.metric("Progress", f"{progress * 100:.0f}%")

            st.progress(progress)
            st.caption(f"{completed}/{total} study sessions complete")

            plan_action1, plan_action2 = st.columns(2)
            with plan_action1:
                if st.button(
                    "Add missed sessions",
                    key=f"extend_{plan['id']}",
                    use_container_width=True
                ):
                    exam_date = convert_date(plan["exam_date"])
                    if exam_date <= date.today():
                        st.warning("The exam date has passed.")
                    else:
                        topic = plan["topics"][0]
                        st.session_state.tasks.append({
                            "subject": plan["subject"],
                            "task": f"Catch-up review: {topic}",
                            "notes": f"Extra session for {plan['name']}.",
                            "due_date": str(date.today()),
                            "priority": "High",
                            "completed": False,
                            "xp_awarded": False,
                            "tags": ["study-plan", plan["id"], "catch-up"],
                            "recurrence": "None",
                            "study_minutes": 0,
                            "subtasks": [
                                {"text": "Review missed material", "completed": False},
                                {"text": "Complete a practice question", "completed": False}
                            ],
                            "plan_id": plan["id"]
                        })
                        save_data()
                        st.session_state.message = {
                            "type": "success",
                            "text": "Added a catch-up session for today."
                        }
                        st.rerun()
            with plan_action2:
                if st.button(
                    "Delete plan",
                    key=f"delete_plan_{plan['id']}",
                    use_container_width=True
                ):
                    st.session_state.study_plans = [
                        item for item in st.session_state.study_plans
                        if item["id"] != plan["id"]
                    ]
                    st.session_state.tasks = [
                        task for task in st.session_state.tasks
                        if task.get("plan_id") != plan["id"]
                    ]
                    save_data()
                    st.rerun()


# =========================================================
# SIDEBAR
# =========================================================

with st.sidebar:

    st.header("👤 Local Account")
    if st.session_state.auth_user is None:
        auth_mode = st.radio(
            "Account action",
            ["Sign in", "Create account", "Password reset"],
            horizontal=True
        )
        auth_username = st.text_input("Username", key="auth_username")
        auth_password = st.text_input(
            "Password",
            type="password",
            key="auth_password"
        )
        reset_token = None
        if auth_mode == "Password reset":
            reset_token = st.text_input("Reset token")
        if st.button("Continue", use_container_width=True):
            if not auth_username.strip():
                st.error("Enter a username.")
            elif auth_mode != "Password reset" and len(auth_password) < 8:
                st.error("Use a username and a password with at least 8 characters.")
            else:
                with sqlite3.connect(DATABASE_FILE) as connection:
                    row = connection.execute(
                        "SELECT password_salt, password_hash, tier, role FROM users WHERE username = ?",
                        (auth_username.strip(),)
                    ).fetchone()

                if auth_mode == "Password reset":
                    if not row:
                        st.error("Account not found.")
                    elif not reset_token:
                        raw_token = create_password_reset_token(auth_username.strip())
                        st.info(
                            "Local reset token generated. "
                            "A hosted email service is not configured."
                        )
                        st.code(raw_token)
                    elif len(auth_password) < 8:
                        st.error("Use a new password with at least 8 characters.")
                    else:
                        salt, password_digest = password_hash(auth_password)
                        if consume_password_reset_token(
                            auth_username.strip(),
                            reset_token,
                            password_digest,
                            salt
                        ):
                            add_audit(auth_username.strip(), "Reset password")
                            st.success("Password reset. Sign in with the new password.")
                        else:
                            st.error("Reset token is invalid or expired.")
                elif auth_mode == "Create account":
                    if row:
                        st.error("That username already exists.")
                    else:
                        salt, password_digest = password_hash(auth_password)
                        with sqlite3.connect(DATABASE_FILE) as connection:
                            account_count = connection.execute(
                                "SELECT COUNT(*) FROM users"
                            ).fetchone()[0]
                            account_role = "owner" if account_count == 0 else "user"
                            connection.execute(
                                "INSERT INTO users "
                                "(username, password_salt, password_hash, tier, role, created_at) "
                                "VALUES (?, ?, ?, 'Free', ?, ?)",
                                (
                                    auth_username.strip(),
                                    salt,
                                    password_digest,
                                    account_role,
                                    datetime.now().isoformat()
                                )
                            )
                        st.session_state.auth_user = auth_username.strip()
                        st.session_state.auth_role = account_role
                        add_audit(auth_username.strip(), "Created local account")
                        st.success("Account created.")
                        st.rerun()
                elif row and password_matches(auth_password, row[0], row[1]):
                    st.session_state.auth_user = auth_username.strip()
                    st.session_state.profile["tier"] = row[2]
                    st.session_state.auth_role = row[3]
                    with sqlite3.connect(DATABASE_FILE) as connection:
                        connection.execute(
                            "UPDATE users SET last_login_at = ? WHERE username = ?",
                            (datetime.now().isoformat(), auth_username.strip())
                        )
                    add_audit(auth_username.strip(), "Signed in")
                    st.success("Signed in.")
                    st.rerun()
                else:
                    st.error("Invalid username or password.")
    else:
        st.success(f"Signed in: {st.session_state.auth_user}")
        with sqlite3.connect(DATABASE_FILE) as connection:
            unread_notifications = connection.execute(
                "SELECT id, title, message FROM notifications "
                "WHERE username = ? AND read = 0 "
                "ORDER BY id DESC LIMIT 5",
                (st.session_state.auth_user,)
            ).fetchall()
        if unread_notifications:
            st.subheader("🔔 Notifications")
            for notification_id, title, message in unread_notifications:
                st.caption(f"{title}: {message}")
            if st.button("Mark notifications read", use_container_width=True):
                with sqlite3.connect(DATABASE_FILE) as connection:
                    connection.execute(
                        "UPDATE notifications SET read = 1 WHERE username = ?",
                        (st.session_state.auth_user,)
                    )
                st.rerun()
        if st.button("Sign Out", use_container_width=True):
            add_audit(st.session_state.auth_user, "Signed out")
            st.session_state.auth_user = None
            st.rerun()

        if st.toggle(
            "In-app notifications",
            value=bool(st.session_state.preferences["in_app_notifications"])
        ) != st.session_state.preferences["in_app_notifications"]:
            st.session_state.preferences["in_app_notifications"] = not st.session_state.preferences["in_app_notifications"]
            save_data()

    st.header("➕ Add Task")

    task_templates = {
        "Custom": ("", ""),
        "Review Chapter": ("Study", "Review chapter notes"),
        "Complete Homework": ("Assignment", "Complete practice problems"),
        "Prepare for Exam": ("Exam", "Review flashcards and practice questions")
    }
    template_name = st.selectbox(
        "Task Template",
        list(task_templates.keys())
    )
    template_subject, template_task = task_templates[template_name]

    with st.form(
        "add_task_form",
        clear_on_submit=True
    ):

        subject = st.text_input("Subject", value=template_subject)

        task_name = st.text_input("Study Task", value=template_task)

        task_notes = st.text_area(
            "Notes",
            placeholder="Optional notes"
        )

        task_tags = st.text_input(
            "Tags",
            placeholder="exam, chapter 4"
        )

        task_subtasks = st.text_area(
            "Subtasks",
            placeholder="One subtask per line"
        )

        due_date = st.date_input(
            "Due Date",
            value=date.today()
        )

        priority = st.selectbox(
            "Priority",
            ["High", "Medium", "Low"]
        )

        recurrence = st.selectbox(
            "Repeat",
            ["None", "Daily", "Weekly", "Monthly"]
        )

        st.caption(
            f"This task is worth "
            f"{get_task_xp(priority)} XP."
        )

        add_task_button = st.form_submit_button(
            "Add Task",
            type="primary",
            use_container_width=True
        )

    if add_task_button:

        if not task_name.strip():
            st.error("Please enter a study task.")

        else:
            new_task = {
                "subject": subject.strip(),
                "task": task_name.strip(),
                "notes": task_notes.strip(),
                "due_date": str(due_date),
                "priority": priority,
                "completed": False,
                "xp_awarded": False,
                "tags": parse_tags(task_tags),
                "recurrence": recurrence,
                "study_minutes": 0,
                "subtasks": parse_subtasks(task_subtasks)
            }

            st.session_state.tasks.append(new_task)

            save_data()

            st.session_state.message = {
                "type": "success",
                "text": "Task added successfully!"
            }

            st.rerun()

    st.divider()

    st.header("⏱ Study Timer")

    timer_task = st.selectbox(
        "Task",
        st.session_state.tasks,
        format_func=lambda task: task["task"],
        key="timer_task",
        index=None
    ) if st.session_state.tasks else None

    timer_col1, timer_col2 = st.columns(2)

    with timer_col1:
        if st.button("Start", use_container_width=True):
            if timer_task is None:
                st.warning("Select a task first.")
            else:
                st.session_state.timer_started_at = datetime.now()
                st.session_state.timer_task_name = timer_task["task"]
                st.rerun()

    with timer_col2:
        if st.button("Stop + Log", use_container_width=True):
            if st.session_state.timer_started_at is None:
                st.warning("The timer is not running.")
            else:
                elapsed_minutes = max(
                    1,
                    int(
                        (datetime.now() - st.session_state.timer_started_at)
                        .total_seconds() // 60
                    )
                )
                log = {
                    "task": st.session_state.get("timer_task_name", "Study session"),
                    "minutes": elapsed_minutes,
                    "logged_at": datetime.now().isoformat()
                }
                st.session_state.study_logs.append(log)

                bonus_xp = min(50, elapsed_minutes // 10)
                st.session_state.xp += bonus_xp
                st.session_state.timer_started_at = None
                st.session_state.timer_task_name = None
                save_data()
                st.session_state.message = {
                    "type": "success",
                    "text": f"Logged {elapsed_minutes} study minutes."
                    + (f" +{bonus_xp} XP!" if bonus_xp else "")
                }
                st.rerun()

    backup_file = os.path.join(APP_FOLDER, "studysmarter_data.backup.json")
    if os.path.exists(backup_file):
                st.divider()
                st.write("Restore your latest automatic backup.")
                if st.button(
                    "Restore Backup",
                    use_container_width=True
                ):
                    try:
                        with open(backup_file, "r", encoding="utf-8") as file:
                            backup_data = json.load(file)

                        st.session_state.xp = int(backup_data.get("xp", 0))
                        st.session_state.tasks = backup_data.get("tasks", [])
                        st.session_state.study_logs = backup_data.get("study_logs", [])
                        st.session_state.study_plans = backup_data.get("study_plans", [])
                        st.session_state.preferences = backup_data.get(
                            "preferences",
                            default_data()["preferences"]
                        )
                        st.session_state.challenges = backup_data.get("challenges", [])
                        st.session_state.study_groups = backup_data.get("study_groups", [])
                        st.session_state.feedback = backup_data.get("feedback", [])
                        st.session_state.profile = backup_data.get(
                            "profile",
                            default_data()["profile"]
                        )
                        st.session_state.deleted_task = None
                        st.session_state.editing_index = None
                        save_data()
                        st.session_state.message = {
                            "type": "success",
                            "text": "Automatic backup restored."
                        }
                        st.rerun()
                    except (json.JSONDecodeError, OSError) as error:
                        st.error(f"Could not restore backup: {error}")

    if st.session_state.timer_started_at is not None:
        elapsed_seconds = int(
            (datetime.now() - st.session_state.timer_started_at)
            .total_seconds()
        )
        elapsed_minutes, elapsed_seconds = divmod(elapsed_seconds, 60)
        elapsed_hours, elapsed_minutes = divmod(elapsed_minutes, 60)
        st.caption(
            f"Running: {elapsed_hours:02d}:{elapsed_minutes:02d}:{elapsed_seconds:02d}"
        )

    st.divider()

    st.header("⭐ XP Rewards")

    st.write("🔴 High Priority: 50 XP")
    st.write("🟡 Medium Priority: 30 XP")
    st.write("🟢 Low Priority: 15 XP")

    st.divider()

    st.header("📤 Export")

    st.download_button(
        label="Download Tasks as CSV",
        data=create_csv(),
        file_name="studysmarter_tasks.csv",
        mime="text/csv",
        use_container_width=True
    )

    st.download_button(
        label="Download Data as JSON",
        data=json.dumps(
            {
                "xp": st.session_state.xp,
                "tasks": st.session_state.tasks,
                "study_logs": st.session_state.study_logs,
                "study_plans": st.session_state.study_plans,
                "preferences": st.session_state.preferences,
                "challenges": st.session_state.challenges,
                "study_groups": st.session_state.study_groups,
                "feedback": st.session_state.feedback,
                "profile": st.session_state.profile
            },
            indent=4
        ),
        file_name="studysmarter_data.json",
        mime="application/json",
        use_container_width=True
    )


# =========================================================
# ACHIEVEMENTS
# =========================================================

st.header("🏅 Achievements")

achievements = [
    ("🌱 First Steps", 15),
    ("🥉 Beginner Scholar", 100),
    ("🥈 Study Warrior", 250),
    ("🥇 Academic Champion", 500),
    ("👑 Study Master", 1000)
]

achievement_columns = st.columns(len(achievements))

for column, achievement in zip(
    achievement_columns,
    achievements
):
    achievement_name, required_xp = achievement

    with column:
        if st.session_state.xp >= required_xp:
            st.success(achievement_name)
            st.caption("Unlocked")

        else:
            st.info(f"🔒 {achievement_name}")
            st.caption(f"Requires {required_xp} XP")
            st.progress(
                min(1.0, st.session_state.xp / required_xp)
            )


# =========================================================
# SEARCH AND FILTER
# =========================================================

st.header("🔍 Search and Filter")

filter_col1, filter_col2, filter_col3, filter_col4, filter_col5, filter_col6 = (
    st.columns(6)
)

with filter_col1:
    search = st.text_input(
        "Search",
        placeholder="Search task, subject, or notes"
    )

with filter_col2:
    priority_filter = st.selectbox(
        "Priority Filter",
        ["All", "High", "Medium", "Low"]
    )

with filter_col3:
    status_filter = st.selectbox(
        "Status Filter",
        ["All", "Incomplete", "Completed"]
    )

with filter_col4:
    sort_option = st.selectbox(
        "Sort Tasks",
        [
            "Due Date: Soonest",
            "Due Date: Latest",
            "Priority: High to Low",
            "Priority: Low to High",
            "Subject: A to Z"
        ]
    )

with filter_col5:
    subject_options = sorted({
        task.get("subject", "").strip()
        for task in st.session_state.tasks
        if task.get("subject", "").strip()
    })
    subject_filter = st.selectbox(
        "Subject Filter",
        ["All"] + subject_options
    )

with filter_col6:
    due_filter = st.selectbox(
        "Due Date",
        ["All", "Overdue", "Today", "Tomorrow", "This Week"]
    )


# =========================================================
# FILTER TASKS
# =========================================================

filtered_tasks = []

for original_index, task in enumerate(
    st.session_state.tasks
):

    task.setdefault("notes", "")
    task.setdefault("xp_awarded", False)
    task.setdefault("tags", [])
    task.setdefault("recurrence", "None")
    task.setdefault("study_minutes", 0)

    search_text = search.lower().strip()

    matches_search = (
        not search_text
        or search_text in task["task"].lower()
        or search_text in task["subject"].lower()
        or search_text in task["notes"].lower()
        or any(search_text in tag.lower() for tag in task["tags"])
    )

    matches_subject = (
        subject_filter == "All"
        or task["subject"] == subject_filter
    )

    matches_priority = (
        priority_filter == "All"
        or task["priority"] == priority_filter
    )

    matches_status = (
        status_filter == "All"
        or (
            status_filter == "Completed"
            and task["completed"]
        )
        or (
            status_filter == "Incomplete"
            and not task["completed"]
        )
    )

    task_due = convert_date(task["due_date"])
    matches_due = (
        due_filter == "All"
        or (
            due_filter == "Overdue"
            and task_due < date.today()
            and not task["completed"]
        )
        or (
            due_filter == "Today"
            and task_due == date.today()
        )
        or (
            due_filter == "Tomorrow"
            and task_due == date.today() + timedelta(days=1)
        )
        or (
            due_filter == "This Week"
            and date.today() <= task_due
            <= date.today() + timedelta(days=7)
        )
    )

    if (
        matches_search
        and matches_priority
        and matches_status
        and matches_subject
        and matches_due
    ):
        filtered_tasks.append(
            (original_index, task)
        )


# =========================================================
# SORT TASKS
# =========================================================

priority_order = {
    "High": 1,
    "Medium": 2,
    "Low": 3
}

if sort_option == "Due Date: Soonest":
    filtered_tasks.sort(
        key=lambda item: convert_date(
            item[1]["due_date"]
        )
    )

elif sort_option == "Due Date: Latest":
    filtered_tasks.sort(
        key=lambda item: convert_date(
            item[1]["due_date"]
        ),
        reverse=True
    )

elif sort_option == "Priority: High to Low":
    filtered_tasks.sort(
        key=lambda item: priority_order.get(
            item[1]["priority"],
            4
        )
    )

elif sort_option == "Priority: Low to High":
    filtered_tasks.sort(
        key=lambda item: priority_order.get(
            item[1]["priority"],
            4
        ),
        reverse=True
    )

elif sort_option == "Subject: A to Z":
    filtered_tasks.sort(
        key=lambda item: item[1]["subject"].lower()
    )


# =========================================================
# DISPLAY TASKS
# =========================================================

st.header("📋 Your Tasks")

if not st.session_state.tasks:

    st.info(
        "No tasks have been added yet. "
        "Use the sidebar to add your first task."
    )

elif not filtered_tasks:

    st.info("No tasks match your filters.")

else:

    for original_index, task in filtered_tasks:

        task_due_date = convert_date(
            task["due_date"]
        )

        task_xp = get_task_xp(
            task["priority"]
        )

        is_overdue = (
            task_due_date < date.today()
            and not task["completed"]
        )

        with st.container(border=True):

            title_col, status_col = st.columns(
                [3, 1]
            )

            with title_col:
                if task["completed"]:
                    st.subheader(
                        f"✅ {task['task']}"
                    )
                else:
                    st.subheader(
                        f"📝 {task['task']}"
                    )

            with status_col:
                if task["completed"]:
                    st.success("Completed")

                elif is_overdue:
                    st.error("Overdue")

                else:
                    st.warning("Incomplete")

            detail_col1, detail_col2, detail_col3, detail_col4 = (
                st.columns(4)
            )

            with detail_col1:
                st.write(
                    f"**Subject:** "
                    f"{task['subject'] or 'Not provided'}"
                )

            with detail_col2:
                st.write(
                    f"**Due Date:** "
                    f"{task['due_date']}"
                )

            with detail_col3:
                st.write(
                    f"**Priority:** "
                    f"{get_priority_icon(task['priority'])} "
                    f"{task['priority']}"
                )

            with detail_col4:
                st.write(
                    f"**Reward:** {task_xp} XP"
                )

            if task.get("notes"):
                with st.expander("View Notes"):
                    st.write(task["notes"])

            if task.get("tags"):
                st.caption(
                    "🏷 " + " · ".join(task["tags"])
                )

            if task.get("recurrence", "None") != "None":
                st.caption(
                    f"🔁 Repeats {task['recurrence'].lower()}"
                )

            if task.get("subtasks"):
                with st.expander("Checklist"):
                    for subtask_index, subtask in enumerate(task["subtasks"]):
                        checked = st.checkbox(
                            subtask["text"],
                            value=subtask["completed"],
                            key=f"subtask_{original_index}_{subtask_index}"
                        )
                        subtask["completed"] = checked

            if is_overdue:
                days_overdue = (
                    date.today() - task_due_date
                ).days

                st.error(
                    f"This task is {days_overdue} "
                    f"day(s) overdue."
                )

            button_col1, button_col2, button_col3 = (
                st.columns(3)
            )

            with button_col1:

                if task["completed"]:

                    if st.button(
                        "Mark Incomplete",
                        key=f"incomplete_{original_index}",
                        use_container_width=True
                    ):
                        selected_task = (
                            st.session_state.tasks[
                                original_index
                            ]
                        )

                        selected_task["completed"] = False

                        if selected_task.get(
                            "xp_awarded",
                            False
                        ):
                            st.session_state.xp = max(
                                0,
                                st.session_state.xp
                                - task_xp
                            )

                            selected_task[
                                "xp_awarded"
                            ] = False

                        save_data()

                        st.session_state.message = {
                            "type": "warning",
                            "text": (
                                f"Task marked incomplete. "
                                f"{task_xp} XP removed."
                            )
                        }

                        st.rerun()

                else:

                    if st.button(
                        "Mark Complete",
                        key=f"complete_{original_index}",
                        type="primary",
                        use_container_width=True
                    ):
                        selected_task = (
                            st.session_state.tasks[
                                original_index
                            ]
                        )

                        old_level = calculate_level(
                            st.session_state.xp
                        )

                        selected_task["completed"] = True

                        if not selected_task.get(
                            "xp_awarded",
                            False
                        ):
                            st.session_state.xp += task_xp
                            selected_task[
                                "xp_awarded"
                            ] = True

                        add_recurrence(selected_task)

                        new_level = calculate_level(
                            st.session_state.xp
                        )

                        save_data()

                        if new_level > old_level:
                            message = (
                                f"🎉 +{task_xp} XP! "
                                f"You reached Level "
                                f"{new_level}!"
                            )
                            st.balloons()

                        else:
                            message = (
                                f"🎉 Task completed! "
                                f"+{task_xp} XP."
                            )

                        st.session_state.message = {
                            "type": "success",
                            "text": message
                        }

                        st.rerun()

            with button_col2:

                if st.button(
                    "Edit Task",
                    key=f"edit_{original_index}",
                    use_container_width=True
                ):
                    st.session_state.editing_index = (
                        original_index
                    )

                    st.rerun()

            with button_col3:

                if st.button(
                    "Delete Task",
                    key=f"delete_{original_index}",
                    use_container_width=True
                ):
                    selected_task = (
                        st.session_state.tasks[
                            original_index
                        ]
                    )

                    if selected_task.get(
                        "xp_awarded",
                        False
                    ):
                        st.session_state.xp = max(
                            0,
                            st.session_state.xp
                            - task_xp
                        )

                    st.session_state.deleted_task = {
                        "task": dict(selected_task),
                        "index": original_index
                    }

                    st.session_state.tasks.pop(
                        original_index
                    )

                    st.session_state.editing_index = None

                    save_data()

                    st.session_state.message = {
                        "type": "warning",
                        "text": "Task deleted."
                    }

                    st.rerun()

if st.session_state.deleted_task is not None:
    deleted = st.session_state.deleted_task
    undo_col1, undo_col2 = st.columns([4, 1])
    with undo_col1:
        st.warning(
            f"Deleted: {deleted['task']['task']}"
        )
    with undo_col2:
        if st.button("Undo", use_container_width=True):
            insert_at = min(
                deleted["index"],
                len(st.session_state.tasks)
            )
            st.session_state.tasks.insert(
                insert_at,
                deleted["task"]
            )

            if deleted["task"].get("xp_awarded", False):
                st.session_state.xp += get_task_xp(
                    deleted["task"]["priority"]
                )

            st.session_state.deleted_task = None
            save_data()
            st.rerun()

# =========================================================
# EDIT TASK
# =========================================================

if st.session_state.editing_index is not None:

    edit_index = st.session_state.editing_index

    if 0 <= edit_index < len(
        st.session_state.tasks
    ):

        selected_task = st.session_state.tasks[
            edit_index
        ]

        st.divider()
        st.header("✏️ Edit Task")

        with st.form("edit_task_form"):

            edited_subject = st.text_input(
                "Subject",
                value=selected_task["subject"]
            )

            edited_task_name = st.text_input(
                "Study Task",
                value=selected_task["task"]
            )

            edited_notes = st.text_area(
                "Notes",
                value=selected_task.get(
                    "notes",
                    ""
                )
            )

            edited_tags = st.text_input(
                "Tags",
                value=", ".join(selected_task.get("tags", []))
            )

            edited_subtasks = st.text_area(
                "Subtasks",
                value="\n".join(
                    subtask["text"]
                    for subtask in selected_task.get("subtasks", [])
                )
            )

            edited_due_date = st.date_input(
                "Due Date",
                value=convert_date(
                    selected_task["due_date"]
                )
            )

            priority_choices = [
                "High",
                "Medium",
                "Low"
            ]

            current_priority_index = (
                priority_choices.index(
                    selected_task["priority"]
                )
                if selected_task["priority"]
                in priority_choices
                else 2
            )

            edited_priority = st.selectbox(
                "Priority",
                priority_choices,
                index=current_priority_index
            )

            recurrence_choices = [
                "None",
                "Daily",
                "Weekly",
                "Monthly"
            ]
            current_recurrence_index = recurrence_choices.index(
                selected_task.get("recurrence", "None")
            ) if selected_task.get("recurrence", "None") in recurrence_choices else 0
            edited_recurrence = st.selectbox(
                "Repeat",
                recurrence_choices,
                index=current_recurrence_index
            )

            save_col, cancel_col = st.columns(2)

            with save_col:
                save_edit_button = (
                    st.form_submit_button(
                        "Save Changes",
                        type="primary",
                        use_container_width=True
                    )
                )

            with cancel_col:
                cancel_edit_button = (
                    st.form_submit_button(
                        "Cancel",
                        use_container_width=True
                    )
                )

        if save_edit_button:

            if not edited_task_name.strip():
                st.error(
                    "The task cannot be empty."
                )

            else:
                old_priority = selected_task["priority"]

                old_xp_value = get_task_xp(
                    old_priority
                )

                new_xp_value = get_task_xp(
                    edited_priority
                )

                if (
                    selected_task.get(
                        "xp_awarded",
                        False
                    )
                    and old_priority != edited_priority
                ):
                    st.session_state.xp = max(
                        0,
                        st.session_state.xp
                        - old_xp_value
                        + new_xp_value
                    )

                selected_task["subject"] = (
                    edited_subject.strip()
                )

                selected_task["task"] = (
                    edited_task_name.strip()
                )

                selected_task["notes"] = (
                    edited_notes.strip()
                )

                selected_task["tags"] = parse_tags(
                    edited_tags
                )

                selected_task["recurrence"] = (
                    edited_recurrence
                )

                old_subtasks = {
                    subtask["text"]: subtask["completed"]
                    for subtask in selected_task.get("subtasks", [])
                }
                selected_task["subtasks"] = [
                    {
                        "text": subtask_text,
                        "completed": old_subtasks.get(subtask_text, False)
                    }
                    for subtask_text in edited_subtasks.splitlines()
                    if subtask_text.strip()
                ]

                selected_task["due_date"] = str(
                    edited_due_date
                )

                selected_task["priority"] = (
                    edited_priority
                )

                st.session_state.editing_index = None

                save_data()

                st.session_state.message = {
                    "type": "success",
                    "text": "Task updated successfully!"
                }

                st.rerun()

        if cancel_edit_button:
            st.session_state.editing_index = None
            st.rerun()


# =========================================================
# STATISTICS
# =========================================================

st.divider()
st.header("📈 Statistics")

high_priority = sum(
    1
    for task in st.session_state.tasks
    if task["priority"] == "High"
)

medium_priority = sum(
    1
    for task in st.session_state.tasks
    if task["priority"] == "Medium"
)

low_priority = sum(
    1
    for task in st.session_state.tasks
    if task["priority"] == "Low"
)

overdue_tasks = sum(
    1
    for task in st.session_state.tasks
    if (
        convert_date(task["due_date"]) < date.today()
        and not task["completed"]
    )
)

stats_col1, stats_col2, stats_col3, stats_col4 = (
    st.columns(4)
)

stats_col1.metric(
    "🔴 High Priority",
    high_priority
)

stats_col2.metric(
    "🟡 Medium Priority",
    medium_priority
)

stats_col3.metric(
    "🟢 Low Priority",
    low_priority
)

stats_col4.metric(
    "⚠️ Overdue",
    overdue_tasks
)

total_study_minutes = sum(
    log["minutes"]
    for log in st.session_state.study_logs
)

study_col1, study_col2 = st.columns(2)
study_col1.metric(
    "Study Minutes Logged",
    total_study_minutes
)
study_col2.metric(
    "Study Sessions",
    len(st.session_state.study_logs)
)

st.subheader("🕘 Recent Activity")
if st.session_state.study_logs:
    for log in reversed(st.session_state.study_logs[-5:]):
        try:
            logged_at = datetime.fromisoformat(
                log["logged_at"]
            ).strftime("%b %d, %Y at %I:%M %p")
        except (KeyError, TypeError, ValueError):
            logged_at = "Unknown time"
        st.write(
            f"📖 **{log.get('task', 'Study session')}** — "
            f"{log.get('minutes', 0)} minutes "
            f"· {logged_at}"
        )
else:
    st.info("Your completed study sessions will appear here.")


# =========================================================
# CUSTOMER FEATURES
# =========================================================

st.divider()
st.header("✨ Personalization and Sharing")

feature_tabs = st.tabs([
    "Profile",
    "Gamification",
    "AI Study Tools",
    "Spaced Repetition",
    "Adaptive Planning",
    "Analytics",
    "Admin",
    "Focus",
    "Calendar",
    "Study Groups",
    "Accessibility",
    "Feedback"
])

with feature_tabs[0]:
    profile_col1, profile_col2 = st.columns(2)
    with profile_col1:
        display_name = st.text_input(
            "Display name",
            value=st.session_state.profile["display_name"]
        )
    with profile_col2:
        tier = st.selectbox(
            "Plan",
            ["Free", "Premium"],
            index=0 if st.session_state.profile["tier"] == "Free" else 1
        )

    if st.button("Save Profile", use_container_width=True):
        st.session_state.profile = {
            "display_name": display_name.strip() or "StudySmarter Learner",
            "tier": tier
        }
        save_data()
        st.success("Profile saved.")

    st.download_button(
        "Download Progress Report",
        data=create_weekly_report(),
        file_name="studysmarter_weekly_report.md",
        mime="text/markdown",
        use_container_width=True
    )

with feature_tabs[1]:
    streak = get_study_streak()
    freezes = int(st.session_state.preferences["streak_freezes"])
    gamification_col1, gamification_col2 = st.columns(2)
    gamification_col1.metric("Study Streak", f"{streak} day(s)")
    gamification_col2.metric("Streak Freezes", freezes)

    challenge_target = 60
    today_minutes = sum(
        log["minutes"]
        for log in st.session_state.study_logs
        if datetime.fromisoformat(log["logged_at"]).date() == date.today()
    )
    st.write(f"Daily 60-minute challenge: {today_minutes}/{challenge_target} minutes")
    st.progress(min(1.0, today_minutes / challenge_target))
    if today_minutes >= challenge_target:
        st.success("Daily challenge complete!")
        st.balloons()

    if st.button("Use a streak freeze", use_container_width=True):
        if freezes > 0:
            st.session_state.preferences["streak_freezes"] = freezes - 1
            save_data()
            st.success("A streak freeze is now available.")
        else:
            st.info("No streak freezes remain.")

with feature_tabs[2]:
    study_source = st.text_area(
        "Paste notes or a topic description",
        height=160,
        placeholder="Paste your study material here..."
    )
    ai_col1, ai_col2 = st.columns(2)
    with ai_col1:
        if st.button("Create Summary", use_container_width=True):
            st.session_state.local_ai_output = create_study_summary(study_source)
    with ai_col2:
        if st.button("Create Practice Questions", use_container_width=True):
            st.session_state.local_ai_output = "\n".join(
                f"{index}. {question}"
                for index, question in enumerate(
                    create_practice_questions(study_source),
                    start=1
                )
            )
    if st.button("Ask OpenAI", use_container_width=True):
        if not study_source.strip():
            st.warning("Paste some study material first.")
        else:
            answer, error = openai_completion(
                "Explain the following study material clearly and create 3 recall questions:\n\n"
                + study_source
            )
            if error:
                st.error(error)
            else:
                st.session_state.local_ai_output = answer
    if st.session_state.get("local_ai_output"):
        st.write(st.session_state.local_ai_output)

with feature_tabs[3]:
    st.subheader("Flashcards")
    card_front = st.text_input("Card front", key="card_front")
    card_back = st.text_input("Card back", key="card_back")
    if st.button("Add Flashcard", use_container_width=True):
        if not st.session_state.auth_user:
            st.warning("Sign in to save flashcards.")
        elif card_front.strip() and card_back.strip():
            with sqlite3.connect(DATABASE_FILE) as connection:
                connection.execute(
                    "INSERT INTO cards "
                    "(username, front, back, interval, ease, due_date, repetitions) "
                    "VALUES (?, ?, ?, 1, 2.5, ?, 0)",
                    (
                        st.session_state.auth_user,
                        card_front.strip(),
                        card_back.strip(),
                        str(date.today())
                    )
                )
            st.success("Flashcard added.")

    if st.session_state.auth_user:
        with sqlite3.connect(DATABASE_FILE) as connection:
            due_cards = connection.execute(
                "SELECT id, front, back FROM cards "
                "WHERE username = ? AND due_date <= ? "
                "ORDER BY due_date LIMIT 1",
                (st.session_state.auth_user, str(date.today()))
            ).fetchone()

        if due_cards:
            card_id, front, back = due_cards
            st.write(f"**{front}**")
            with st.expander("Reveal answer"):
                st.write(back)
            quality_cols = st.columns(4)
            labels = ["Again", "Hard", "Good", "Easy"]
            values = [1, 3, 4, 5]
            for column, label, value in zip(quality_cols, labels, values):
                if column.button(label, use_container_width=True):
                    schedule_card_review(card_id, value)
                    st.rerun()
        else:
            st.info("No flashcards are due.")

with feature_tabs[4]:
    st.subheader("Adaptive Recommendations")
    recommendations = get_adaptive_recommendations()
    if recommendations:
        for recommendation in recommendations:
            st.write(f"• {recommendation}")
    else:
        st.success("No urgent adjustments are needed.")

    if st.button("Auto-reschedule overdue tasks", use_container_width=True):
        changed = 0
        for task in st.session_state.tasks:
            if not task["completed"] and convert_date(task["due_date"]) < date.today():
                task["due_date"] = str(date.today())
                changed += 1
        if changed:
            save_data()
            st.success(f"Moved {changed} overdue task(s) to today.")
            st.rerun()
        else:
            st.info("No overdue tasks need rescheduling.")

with feature_tabs[5]:
    st.subheader("Personal Analytics")
    subject_minutes = {}
    for log in st.session_state.study_logs:
        subject = log.get("task", "General")
        subject_minutes[subject] = subject_minutes.get(subject, 0) + log.get("minutes", 0)
    if subject_minutes:
        st.bar_chart(subject_minutes)
    else:
        st.info("Complete study sessions to build analytics.")
    st.caption(
        f"Average minutes per session: "
        f"{round(sum(log.get('minutes', 0) for log in st.session_state.study_logs) / max(1, len(st.session_state.study_logs)), 1)}"
    )

with feature_tabs[6]:
    st.subheader("Support and Audit")
    if st.session_state.auth_role not in ("owner", "admin", "support"):
        st.info("Admin tools require an owner, admin, or support role.")
    else:
        st.metric("Feedback entries", len(st.session_state.feedback))
        st.metric("Study users", len(st.session_state.study_groups))
        if st.session_state.feedback:
            for item in reversed(st.session_state.feedback[-10:]):
                st.write(f"**{item['type']}** — {item['text']}")
        with sqlite3.connect(DATABASE_FILE) as connection:
            audit_rows = connection.execute(
                "SELECT username, action, created_at FROM audit_log "
                "ORDER BY id DESC LIMIT 10"
            ).fetchall()
        if audit_rows:
            st.write("**Recent audit events**")
            for username, action, created_at in audit_rows:
                st.caption(f"{username}: {action} · {created_at}")

with feature_tabs[7]:
    focus_goal = st.number_input(
        "Focus goal (minutes)",
        min_value=5,
        max_value=180,
        value=int(st.session_state.preferences["focus_goal_minutes"])
    )
    if st.button("Save Focus Goal", use_container_width=True):
        st.session_state.preferences["focus_goal_minutes"] = int(focus_goal)
        save_data()
        st.success("Focus goal saved.")

    st.info(
        "Focus mode works best with a selected task and the Study Timer in the sidebar."
    )

with feature_tabs[8]:
    st.download_button(
        "Download Calendar (.ics)",
        data=create_calendar_export(),
        file_name="studysmarter_tasks.ics",
        mime="text/calendar",
        use_container_width=True
    )
    st.caption("Import this file into Google Calendar, Outlook, or Apple Calendar.")

with feature_tabs[9]:
    group_name = st.text_input("Study group name", placeholder="COS 550 Study Group")
    if st.button("Create or join local study group", use_container_width=True):
        if group_name.strip():
            if group_name.strip() not in st.session_state.study_groups:
                st.session_state.study_groups.append(group_name.strip())
                save_data()
            st.success(f"Added {group_name.strip()} to your study groups.")

    if st.session_state.study_groups:
        st.write("**Your groups**")
        for group in st.session_state.study_groups:
            st.write(f"👥 {group}")

with feature_tabs[10]:
    language = st.selectbox(
        "Language",
        ["English", "Español", "Français"],
        index=["English", "Español", "Français"].index(
            st.session_state.preferences["language"]
        )
    )
    high_contrast = st.toggle(
        "High contrast",
        value=bool(st.session_state.preferences["high_contrast"])
    )
    if st.button("Apply Accessibility Settings", use_container_width=True):
        st.session_state.preferences["language"] = language
        st.session_state.preferences["high_contrast"] = high_contrast
        save_data()
        st.success("Accessibility settings saved.")

    if high_contrast:
        st.markdown(
            "<style>"
            "body, div, p, span, label {color: #000 !important;}"
            ".stApp {background: #fff !important;}"
            "</style>",
            unsafe_allow_html=True
        )

with feature_tabs[11]:
    feedback_type = st.selectbox(
        "Feedback type",
        ["Idea", "Bug", "Praise", "Question"]
    )
    feedback_text = st.text_area("Tell us what would improve StudySmarter")
    if st.button("Submit Feedback", use_container_width=True):
        if feedback_text.strip():
            st.session_state.feedback.append({
                "type": feedback_type,
                "text": feedback_text.strip(),
                "created_at": datetime.now().isoformat()
            })
            save_data()
            st.success("Thank you for your feedback.")
        else:
            st.warning("Please enter feedback before submitting.")


# =========================================================
# RESET XP
# =========================================================

st.divider()
st.header("⚙️ XP Options")

with st.popover(
    "Reset XP",
    use_container_width=True
):

    st.warning(
        "This resets your XP and level. "
        "Your tasks will stay saved."
    )

    if st.button(
        "Confirm XP Reset",
        type="primary",
        use_container_width=True
    ):
        st.session_state.xp = 0

        for task in st.session_state.tasks:
            task["xp_awarded"] = False

        save_data()

        st.session_state.message = {
            "type": "warning",
            "text": "Your XP has been reset."
        }

        st.rerun()


# =========================================================
# FOOTER
# =========================================================

st.divider()
st.caption("StudySmarter © 2026")