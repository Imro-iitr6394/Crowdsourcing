import random
from pathlib import Path

from database import SessionLocal, engine, Base
from models import Participant, AudioFile

# ─────────────────────────────────────────────
# This file creates all tables and inserts
# dummy data so we have something to work with.
# Run this ONCE before starting the server.
# ─────────────────────────────────────────────

def create_tables():
    """Creates all tables defined in models.py into the SQLite file."""
    Base.metadata.create_all(bind=engine)
    print("All tables created.")


def load_random_audio_filenames(count: int = 30) -> list[str]:
    """Load a random set of audio filenames from the local audios folder."""
    audio_dir = Path(__file__).resolve().parent / "audios"
    if not audio_dir.exists():
        raise FileNotFoundError(f"Audio folder not found: {audio_dir}")

    available_files = [path.name for path in audio_dir.rglob("*") if path.is_file()]
    if len(available_files) < count:
        raise ValueError(
            f"Need at least {count} audio files in {audio_dir}, but found only {len(available_files)}."
        )

    return random.sample(available_files, count)


def insert_dummy_participants(db):
    """Insert 6 dummy participants into Table A."""

    # Check if data already exists to avoid duplicates
    existing = db.query(Participant).first()
    if existing:
        print("Participants already exist. Skipping insert.")
        return

    participants = [
        Participant(name="Alice",  email="alice@example.com"),
        Participant(name="Bob",    email="bob@example.com"),
        Participant(name="Carol",  email="carol@example.com"),
        Participant(name="Dave",   email="dave@example.com"),
        Participant(name="Eve",    email="eve@example.com"),
        Participant(name="Frank",  email="frank@example.com"),
    ]

    db.add_all(participants)
    db.commit()
    print(f"Inserted {len(participants)} participants.")


def insert_dummy_audio_files(db):
    """Insert 30 real audio filenames from the local audios folder into Table B."""

    selected_filenames = load_random_audio_filenames(30)
    existing_files = db.query(AudioFile).order_by(AudioFile.id).all()

    if not existing_files:
        audio_files = [AudioFile(file_name=file_name) for file_name in selected_filenames]
        db.add_all(audio_files)
        db.commit()
        print(f"Inserted {len(audio_files)} audio files from the audios folder.")
        return

    if len(existing_files) != 30:
        raise ValueError(
            f"Expected 30 existing audio rows to refresh, but found {len(existing_files)}. "
            "Please clean the audio_files table manually before reseeding."
        )

    for audio_row, file_name in zip(existing_files, selected_filenames):
        audio_row.file_name = file_name

    db.commit()
    print("Replaced existing audio file names with 30 random files from the audios folder.")


if __name__ == "__main__":
    create_tables()
    db = SessionLocal()
    try:
        insert_dummy_participants(db)
        insert_dummy_audio_files(db)
        print("Dummy data ready.")
    finally:
        db.close()
