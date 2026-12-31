import json
import os
from datetime import date, timedelta


APP_FOLDER = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(APP_FOLDER, "studysmarter_data.json")
PRIORITY_XP = {"High": 50, "Medium": 30, "Low": 15}

tasks = []
xp = 0
study_logs = []
study_plans = []
preferences = {
    "language": "English",
    "high_contrast": False,
    "focus_goal_minutes": 25,
    "streak_freezes": 1,
    "in_app_notifications": True,
    "quiet_hours_start": "22:00",
    "quiet_hours_end": "07:00"
}
challenges = []
study_groups = []
feedback = []
profile = {"display_name": "StudySmarter Learner", "tier": "Free"}
deleted_task = None


def default_data():
    return {
        "xp": 0,
        "tasks": [],
        "study_logs": [],
        "study_plans": [],
        "preferences": preferences,
        "challenges": [],
        "study_groups": [],
        "feedback": [],
        "profile": profile
    }


def load_data():
    global tasks, xp, study_logs, study_plans
    global preferences, challenges, study_groups, feedback, profile

    if not os.path.exists(DATA_FILE):
        data = default_data()
    else:
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as file:
                data = json.load(file)
        except (json.JSONDecodeError, OSError):
            data = default_data()

        if isinstance(data, list):
            data = {"xp": 0, "tasks": data, "study_logs": [], "study_plans": []}

    xp = int(data.get("xp", 0))
    tasks = data.get("tasks", [])
    study_logs = data.get("study_logs", [])
    study_plans = data.get("study_plans", [])
    preferences = data.get("preferences", preferences)
    challenges = data.get("challenges", [])
    study_groups = data.get("study_groups", [])
    feedback = data.get("feedback", [])
    profile = data.get("profile", profile)

    for task in tasks:
        task.setdefault("subject", "")
        task.setdefault("task", "")
        task.setdefault("notes", "")
        task.setdefault("due_date", str(date.today()))
        task.setdefault("priority", "Low")
        task.setdefault("completed", False)
        task.setdefault("xp_awarded", False)
        task.setdefault("tags", [])
        task.setdefault("recurrence", "None")
        task.setdefault("subtasks", [])


def save_data():
    data = {
        "xp": xp,
        "tasks": tasks,
        "study_logs": study_logs,
        "study_plans": study_plans,
        "preferences": preferences,
        "challenges": challenges,
        "study_groups": study_groups,
        "feedback": feedback,
        "profile": profile
    }
    temporary_file = DATA_FILE + ".tmp"
    try:
        with open(temporary_file, "w", encoding="utf-8") as file:
            json.dump(data, file, indent=4)
        os.replace(temporary_file, DATA_FILE)
    except OSError as error:
        print(f"Could not save data: {error}")


def create_task():
    subject = input("Enter subject: ")
    task_name = input("Enter study task: ")
    due_date = input("Enter due date (YYYY-MM-DD): ")
    priority = input("Enter priority (High/Medium/Low): ")
    tags_text = input("Enter tags separated by commas: ")
    recurrence = input("Repeat (None/Daily/Weekly/Monthly): ")

    if not task_name.strip():
        print("No task provided.")
        return

    if priority not in PRIORITY_XP:
        priority = "Low"
    if recurrence not in ("None", "Daily", "Weekly", "Monthly"):
        recurrence = "None"

    task = {
        "subject": subject.strip(),
        "task": task_name.strip(),
        "due_date": due_date.strip(),
        "priority": priority,
        "completed": False,
        "notes": "",
        "xp_awarded": False,
        "tags": [
            tag.strip()
            for tag in tags_text.split(",")
            if tag.strip()
        ],
        "recurrence": recurrence,
        "study_minutes": 0,
        "subtasks": []
    }
    tasks.append(task)
    save_data()
    print("Study task added!")


def view_tasks():
    if not tasks:
        print("No tasks available.")
        return

    print("\n===== Study Tasks =====")
    for index, task in enumerate(tasks, start=1):
        status = "Completed" if task["completed"] else "Incomplete"
        tags = ", ".join(task.get("tags", [])) or "None"
        print(
            f"\nTask #{index}\n"
            f"Subject: {task['subject']}\n"
            f"Task: {task['task']}\n"
            f"Notes: {task['notes']}\n"
            f"Due Date: {task['due_date']}\n"
            f"Priority: {task['priority']}\n"
            f"Tags: {tags}\n"
            f"Repeat: {task.get('recurrence', 'None')}\n"
            f"Status: {status}"
        )


def delete_task():
    global deleted_task
    if not tasks:
        print("No tasks to delete.")
        return

    view_tasks()
    try:
        index = int(input("Enter task number to delete: ")) - 1
        if not 0 <= index < len(tasks):
            print("Invalid task number.")
            return
    except ValueError:
        print("Please enter a valid number.")
        return

    deleted_task = dict(tasks[index])
    removed = tasks.pop(index)
    if removed.get("xp_awarded", False):
        award_xp(removed["priority"], subtract=True)
    save_data()
    print(f"Deleted: {removed['task']}")


def undo_delete():
    global deleted_task
    if deleted_task is None:
        print("Nothing to undo.")
        return
    tasks.append(deleted_task)
    if deleted_task.get("xp_awarded", False):
        award_xp(deleted_task["priority"])
    deleted_task = None
    save_data()
    print("Deletion undone.")


def award_xp(priority, subtract=False):
    global xp
    amount = PRIORITY_XP.get(priority, 15)
    xp = max(0, xp - amount) if subtract else xp + amount


def complete_task():
    global xp
    if not tasks:
        print("No tasks available.")
        return

    view_tasks()
    try:
        index = int(input("Task number completed: ")) - 1
        if not 0 <= index < len(tasks):
            print("Invalid task number.")
            return
    except ValueError:
        print("Enter a valid number.")
        return

    task = tasks[index]
    if not task["completed"]:
        task["completed"] = True
        if not task.get("xp_awarded", False):
            award_xp(task["priority"])
            task["xp_awarded"] = True

        recurrence = task.get("recurrence", "None")
        days = {"Daily": 1, "Weekly": 7, "Monthly": 30}.get(recurrence)
        if days:
            try:
                next_due = date.fromisoformat(task["due_date"]) + timedelta(days=days)
                next_task = dict(task)
                next_task["due_date"] = str(next_due)
                next_task["completed"] = False
                next_task["xp_awarded"] = False
                tasks.append(next_task)
            except ValueError:
                pass

    save_data()
    print("Task marked as complete!")


def statistics():
    total = len(tasks)
    completed = sum(task["completed"] for task in tasks)
    remaining = total - completed
    overdue = sum(
        not task["completed"]
        and task["due_date"] < str(date.today())
        for task in tasks
    )


def view_study_plans():
    if not study_plans:
        print("No study plans available.")
        return

    print("\n===== Study Plans =====")
    for plan in study_plans:
        plan_tasks = [
            task for task in tasks
            if task.get("plan_id") == plan["id"]
        ]
        completed = sum(task["completed"] for task in plan_tasks)
        total = len(plan_tasks)
        print(
            f"\nPlan: {plan['name']}\n"
            f"Subject: {plan['subject']}\n"
            f"Exam Date: {plan['exam_date']}\n"
            f"Progress: {completed}/{total}"
        )
    study_minutes = sum(log["minutes"] for log in study_logs)
    print(
        f"\nTotal Tasks: {total}\n"
        f"Completed: {completed}\n"
        f"Remaining: {remaining}\n"
        f"Overdue: {overdue}\n"
        f"XP: {xp}\n"
        f"Study Minutes: {study_minutes}"
    )


def log_study_session():
    if not tasks:
        print("No tasks available.")
        return
    view_tasks()
    try:
        index = int(input("Select task number: ")) - 1
        minutes = int(input("Minutes studied: "))
        if not 0 <= index < len(tasks) or minutes < 1:
            print("Invalid selection.")
            return
    except ValueError:
        print("Enter a valid number.")
        return

    from datetime import datetime
    study_logs.append({
        "task": tasks[index]["task"],
        "minutes": minutes,
        "logged_at": datetime.now().isoformat()
    })
    global xp
    xp += min(50, minutes // 10)
    save_data()
    print("Study session logged!")


def main():
    load_data()
    while True:
        print(
            "\n===== StudySmarter =====\n"
            "1. Create Task\n"
            "2. View Tasks\n"
            "3. Delete Task\n"
            "4. Undo Delete\n"
            "5. Statistics\n"
            "6. Complete Task\n"
            "7. Log Study Session\n"
            "8. View Study Plans\n"
            "9. Exit"
        )
        choice = input("Choose an option: ")

        if choice == "1":
            create_task()
        elif choice == "2":
            view_tasks()
        elif choice == "3":
            delete_task()
        elif choice == "4":
            undo_delete()
        elif choice == "5":
            statistics()
        elif choice == "6":
            complete_task()
        elif choice == "7":
            log_study_session()
        elif choice == "8":
            view_study_plans()
        elif choice == "9":
            print("Exiting StudySmarter...")
            break
        else:
            print("Invalid option.")


if __name__ == "__main__":
    main()
