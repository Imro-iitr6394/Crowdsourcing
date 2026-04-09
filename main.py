import os
import shutil
import subprocess
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import Base, engine, ensure_schema, get_db
from distributor import run_distribution
from models import Annotation, AudioFile, FilenameMapping, Participant, Review
from reviewer import (
    VALID_ANNOTATION_CATEGORIES,
    create_annotation_records,
    get_anonymous_file_identifier,
    get_participant_scores,
    get_review_progress_summary,
    get_review_queue,
    get_target_annotator_group_for_reviewer,
    submit_annotation,
    submit_review,
)


Base.metadata.create_all(bind=engine)
ensure_schema()

app = FastAPI(title="Audio Annotation Crowdsourcing API")
AUDIO_DIR = Path(__file__).resolve().parent / "audios"
AUDACITY_LAUNCH_DIR = Path(__file__).resolve().parent / ".audacity_review_launches"


def resolve_audio_path(file_name: str) -> Path:
    path = AUDIO_DIR / file_name
    if not path.exists() or not path.is_file():
        raise HTTPException(status_code=404, detail=f"Audio file not found on disk: {file_name}")
    return path


def resolve_review_audio_for_reviewer(reviewer_id: int, annotation_id: int, db: Session) -> tuple[Participant, Annotation, Path]:
    reviewer = db.query(Participant).filter(Participant.id == reviewer_id).first()
    if not reviewer:
        raise HTTPException(status_code=404, detail="Reviewer not found.")
    if reviewer.group_id is None:
        raise HTTPException(status_code=400, detail="Distribution has not been run yet.")

    annotation = db.query(Annotation).filter(Annotation.id == annotation_id).first()
    if not annotation:
        raise HTTPException(status_code=404, detail="Annotation not found.")
    if annotation.status != "submitted":
        raise HTTPException(status_code=400, detail="Audio is not reviewable until the annotation is submitted.")
    if annotation.participant_id == reviewer_id:
        raise HTTPException(status_code=403, detail="You cannot review your own annotation.")

    annotator = db.query(Participant).filter(Participant.id == annotation.participant_id).first()
    if not annotator or annotator.group_id is None:
        raise HTTPException(status_code=400, detail="Annotation owner is not assigned to a reviewable group.")

    try:
        allowed_group_id = get_target_annotator_group_for_reviewer(reviewer.group_id, db)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if annotator.group_id != allowed_group_id:
        raise HTTPException(
            status_code=403,
            detail=(
                f"Reviewer group {reviewer.group_id} can only review audio from group "
                f"{allowed_group_id}, not group {annotator.group_id}."
            ),
        )

    return reviewer, annotation, resolve_audio_path(annotation.audio_file.file_name)


def find_audacity_executable() -> str:
    candidates = []

    env_path = os.getenv("AUDACITY_PATH")
    if env_path:
        candidates.append(env_path)

    which_path = shutil.which("audacity") or shutil.which("Audacity.exe")
    if which_path:
        candidates.append(which_path)

    candidates.extend(
        [
            r"C:\Program Files\Audacity\Audacity.exe",
            r"C:\Program Files (x86)\Audacity\Audacity.exe",
            str(Path.home() / "AppData" / "Local" / "Programs" / "Audacity" / "Audacity.exe"),
        ]
    )

    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return str(Path(candidate))

    raise HTTPException(
        status_code=500,
        detail=(
            "Audacity executable not found. Set AUDACITY_PATH or install Audacity in a standard Windows location."
        ),
    )


def launch_in_audacity(file_path: Path) -> str:
    audacity_executable = find_audacity_executable()

    try:
        subprocess.Popen([audacity_executable, str(file_path)])
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to launch Audacity: {exc}") from exc

    return audacity_executable


def prepare_anonymous_review_copy(reviewer_id: int, annotation: Annotation, db: Session) -> Path:
    """
    Creates a reviewer-specific anonymous copy so Audacity does not expose the original filename.
    """
    source_path = resolve_audio_path(annotation.audio_file.file_name)
    anonymous_name = get_anonymous_file_identifier(annotation.participant_id, annotation.audio_file_id, db)
    anonymous_filename = Path(anonymous_name).name

    if not Path(anonymous_filename).suffix:
        anonymous_filename = f"{anonymous_filename}{source_path.suffix}"

    AUDACITY_LAUNCH_DIR.mkdir(exist_ok=True)
    launch_path = AUDACITY_LAUNCH_DIR / anonymous_filename
    shutil.copy2(source_path, launch_path)
    return launch_path


class AnnotationSubmit(BaseModel):
    participant_id: int
    audio_file_id: int
    annotation_text: str


class ReviewSubmit(BaseModel):
    reviewer_id: int
    annotation_id: int
    score: int


@app.get("/")
def root():
    return {
        "message": "Annotation API is running.",
        "annotation_categories": list(VALID_ANNOTATION_CATEGORIES),
        "review_score_range": {"min": 1, "max": 5},
    }


@app.get("/participants")
def get_participants(db: Session = Depends(get_db)):
    participants = db.query(Participant).all()
    return [
        {
            "id": participant.id,
            "name": participant.name,
            "email": participant.email,
            "group_id": participant.group_id,
        }
        for participant in participants
    ]


@app.get("/audio-files")
def get_audio_files(db: Session = Depends(get_db)):
    files = db.query(AudioFile).all()
    return [
        {
            "id": audio_file.id,
            "file_name": audio_file.file_name,
            "group_id": audio_file.group_id,
        }
        for audio_file in files
    ]


@app.post("/admin/distribute")
def distribute(db: Session = Depends(get_db)):
    try:
        return run_distribution(db)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/admin/mappings")
def get_mappings(db: Session = Depends(get_db)):
    mappings = db.query(FilenameMapping).all()
    return [
        {
            "mapping_id": mapping.id,
            "participant_id": mapping.participant_id,
            "participant_name": mapping.participant.name,
            "audio_file_id": mapping.audio_file_id,
            "original_filename": mapping.audio_file.file_name,
            "anonymized_filename": mapping.anonymized_filename,
        }
        for mapping in mappings
    ]


@app.get("/participant/{participant_id}/files")
def get_participant_files(participant_id: int, db: Session = Depends(get_db)):
    participant = db.query(Participant).filter(Participant.id == participant_id).first()
    if not participant:
        raise HTTPException(status_code=404, detail="Participant not found.")

    if participant.group_id is None:
        raise HTTPException(status_code=400, detail="Distribution has not been run yet.")

    mappings = db.query(FilenameMapping).filter(FilenameMapping.participant_id == participant_id).all()

    return {
        "participant_id": participant.id,
        "participant_name": participant.name,
        "group_id": participant.group_id,
        "total_files": len(mappings),
        "files": [{"anonymized_filename": mapping.anonymized_filename} for mapping in mappings],
    }


@app.get("/participant/{participant_id}/audio/{audio_file_id}")
def stream_participant_audio(participant_id: int, audio_file_id: int, db: Session = Depends(get_db)):
    participant = db.query(Participant).filter(Participant.id == participant_id).first()
    if not participant:
        raise HTTPException(status_code=404, detail="Participant not found.")

    mapping = db.query(FilenameMapping).filter(
        FilenameMapping.participant_id == participant_id,
        FilenameMapping.audio_file_id == audio_file_id,
    ).first()
    if not mapping:
        raise HTTPException(status_code=403, detail="This audio file is not assigned to the participant.")

    file_path = resolve_audio_path(mapping.audio_file.file_name)
    return FileResponse(path=file_path, media_type="audio/mpeg", filename=mapping.audio_file.file_name)


@app.get("/admin/lookup/{anonymized_filename}")
def lookup_original(anonymized_filename: str, db: Session = Depends(get_db)):
    mapping = db.query(FilenameMapping).filter(
        FilenameMapping.anonymized_filename == anonymized_filename
    ).first()

    if not mapping:
        raise HTTPException(status_code=404, detail="Anonymized filename not found.")

    return {
        "anonymized_filename": mapping.anonymized_filename,
        "original_filename": mapping.audio_file.file_name,
        "participant_name": mapping.participant.name,
        "participant_id": mapping.participant_id,
        "group_id": mapping.participant.group_id,
    }


@app.post("/admin/reset")
def reset_distribution(db: Session = Depends(get_db)):
    db.query(Review).delete()
    db.query(Annotation).delete()
    db.query(FilenameMapping).delete()

    db.query(Participant).update({"group_id": None})
    db.query(AudioFile).update({"group_id": None})

    db.commit()
    return {"status": "reset complete. You can run /admin/distribute again."}


@app.post("/admin/create-annotations")
def create_annotations(db: Session = Depends(get_db)):
    try:
        total = create_annotation_records(db)
        return {"status": "success", "message": f"Created {total} pending annotation records."}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/participant/{participant_id}/annotations")
def get_annotation_queue(participant_id: int, db: Session = Depends(get_db)):
    participant = db.query(Participant).filter(Participant.id == participant_id).first()
    if not participant:
        raise HTTPException(status_code=404, detail="Participant not found.")

    annotations = db.query(Annotation).filter(Annotation.participant_id == participant_id).all()
    if not annotations:
        raise HTTPException(status_code=400, detail="No annotation records found. Run /admin/create-annotations first.")

    pending = []
    submitted = []

    for annotation in annotations:
        display_name = get_anonymous_file_identifier(participant_id, annotation.audio_file_id, db)
        entry = {
            "annotation_id": annotation.id,
            "audio_file_id": annotation.audio_file_id,
            "display_filename": display_name,
            "anonymous_file_identifier": display_name,
            "annotation_category": annotation.annotation_text,
            "annotation_text": annotation.annotation_text,
            "status": annotation.status,
            "final_score": annotation.final_score,
        }

        if annotation.status == "pending":
            pending.append(entry)
        else:
            submitted.append(entry)

    return {
        "participant_id": participant_id,
        "participant_name": participant.name,
        "allowed_categories": list(VALID_ANNOTATION_CATEGORIES),
        "pending_count": len(pending),
        "submitted_count": len(submitted),
        "pending": pending,
        "submitted": submitted,
    }


@app.post("/annotation/submit")
def submit_annotation_route(body: AnnotationSubmit, db: Session = Depends(get_db)):
    try:
        return submit_annotation(
            participant_id=body.participant_id,
            audio_file_id=body.audio_file_id,
            annotation_text=body.annotation_text,
            db=db,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/participant/{reviewer_id}/review-queue")
def get_review_queue_route(reviewer_id: int, db: Session = Depends(get_db)):
    try:
        queue = get_review_queue(reviewer_id, db)
        return {
            "reviewer_id": reviewer_id,
            "total_to_review": len(queue),
            "reviewed_count": sum(1 for item in queue if item["already_reviewed"]),
            "pending_count": sum(1 for item in queue if not item["already_reviewed"]),
            "queue": queue,
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/participant/{reviewer_id}/review-progress")
def get_review_progress_route(reviewer_id: int, db: Session = Depends(get_db)):
    try:
        return get_review_progress_summary(reviewer_id, db)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/participant/{reviewer_id}/review-audio/{annotation_id}")
def stream_review_audio(reviewer_id: int, annotation_id: int, db: Session = Depends(get_db)):
    _, annotation, file_path = resolve_review_audio_for_reviewer(reviewer_id, annotation_id, db)
    return FileResponse(path=file_path, media_type="audio/mpeg", filename=annotation.audio_file.file_name)


@app.post("/participant/{reviewer_id}/review-audio/{annotation_id}/open-in-audacity")
def open_review_audio_in_audacity(reviewer_id: int, annotation_id: int, db: Session = Depends(get_db)):
    reviewer, annotation, _ = resolve_review_audio_for_reviewer(reviewer_id, annotation_id, db)
    launch_path = prepare_anonymous_review_copy(reviewer.id, annotation, db)
    audacity_executable = launch_in_audacity(launch_path)

    return {
        "status": "opened",
        "reviewer_id": reviewer.id,
        "annotation_id": annotation.id,
        "anonymous_file_identifier": get_anonymous_file_identifier(annotation.participant_id, annotation.audio_file_id, db),
        "audio_file_id": annotation.audio_file_id,
        "audacity_path": audacity_executable,
        "opened_file_path": str(launch_path),
    }


@app.post("/review/submit")
def submit_review_route(body: ReviewSubmit, db: Session = Depends(get_db)):
    try:
        return submit_review(
            reviewer_id=body.reviewer_id,
            annotation_id=body.annotation_id,
            score=body.score,
            db=db,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/participant/{participant_id}/scores")
def get_scores(participant_id: int, db: Session = Depends(get_db)):
    try:
        return get_participant_scores(participant_id, db)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/admin/reviews")
def get_all_reviews(db: Session = Depends(get_db)):
    reviews = db.query(Review).all()
    return [
        {
            "review_id": review.id,
            "annotation_id": review.annotation_id,
            "reviewer_name": review.reviewer.name,
            "annotator_name": review.annotation.participant.name,
            "anonymous_file_identifier": get_anonymous_file_identifier(
                review.annotation.participant_id, review.annotation.audio_file_id, db
            ),
            "annotation_category": review.annotation.annotation_text,
            "score": review.score,
            "score_label": f"{review.score}/5",
            "average_score": review.average_score,
            "final_score": review.annotation.final_score,
        }
        for review in reviews
    ]
