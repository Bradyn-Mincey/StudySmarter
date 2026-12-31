import hashlib
import json
import os
import shutil
import sys
from datetime import datetime

from cryptography.fernet import Fernet
from base64 import urlsafe_b64encode


APP_FOLDER = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(APP_FOLDER, "studysmarter_data.json")


def validate_data(data):
    if not isinstance(data, dict):
        raise ValueError("Backup must contain a JSON object.")
    if not isinstance(data.get("tasks", []), list):
        raise ValueError("Tasks must be a list.")
    if not isinstance(data.get("study_logs", []), list):
        raise ValueError("Study logs must be a list.")
    if not isinstance(data.get("study_plans", []), list):
        raise ValueError("Study plans must be a list.")
    int(data.get("xp", 0))


def create_backup(destination=None):
    if not os.path.exists(DATA_FILE):
        raise FileNotFoundError(DATA_FILE)
    with open(DATA_FILE, "r", encoding="utf-8") as file:
        data = json.load(file)
    validate_data(data)

    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    destination = destination or os.path.join(
        APP_FOLDER,
        "backups",
        f"studysmarter-{timestamp}.json"
    )
    os.makedirs(os.path.dirname(destination), exist_ok=True)

    backup_key = os.getenv("STUDYSMARTER_BACKUP_KEY")
    if backup_key:
        key = urlsafe_b64encode(hashlib.sha256(
            backup_key.encode("utf-8")
        ).digest())
        encrypted = Fernet(key).encrypt(
            json.dumps(data, indent=4).encode("utf-8")
        )
        destination += ".encrypted"
        with open(destination, "wb") as file:
            file.write(encrypted)
    else:
        shutil.copy2(DATA_FILE, destination)
    print(destination)
    return destination


def restore_backup(source):
    backup_key = os.getenv("STUDYSMARTER_BACKUP_KEY")
    if source.endswith(".encrypted"):
        if not backup_key:
            raise ValueError("STUDYSMARTER_BACKUP_KEY is required for an encrypted backup.")
        key = urlsafe_b64encode(hashlib.sha256(
            backup_key.encode("utf-8")
        ).digest())
        with open(source, "rb") as file:
            raw_data = Fernet(key).decrypt(file.read())
        data = json.loads(raw_data.decode("utf-8"))
    else:
        with open(source, "r", encoding="utf-8") as file:
            data = json.load(file)

    validate_data(data)
    temporary_file = DATA_FILE + ".restore.tmp"
    with open(temporary_file, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=4)
    os.replace(temporary_file, DATA_FILE)
    print(f"Restored: {source}")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "restore":
        restore_backup(sys.argv[2])
    else:
        create_backup(sys.argv[1] if len(sys.argv) > 1 else None)
