from sqlalchemy.orm import Session

from models import Annotation, AudioFile, FilenameMapping, Participant, Review


VALID_ANNOTATION_CATEGORIES = ("Normal", "Murmur", "Noisy")
MIN_REVIEW_SCORE = 1
MAX_REVIEW_SCORE = 5


def normalize_annotation_category(annotation_text: str) -> str:
    """
    Enforces the supported annotation categories while accepting case-insensitive input.
    """
    normalized = (annotation_text or "").strip().lower()
    category_map = {category.lower(): category for category in VALID_ANNOTATION_CATEGORIES}

    if normalized not in category_map:
        allowed = ", ".join(VALID_ANNOTATION_CATEGORIES)
        raise ValueError(f"Annotation must be one of: {allowed}.")

    return category_map[normalized]


def get_anonymous_file_identifier(participant_id: int, audio_file_id: int, db: Session) -> str:
    mapping = db.query(FilenameMapping).filter(
        FilenameMapping.participant_id == participant_id,
        FilenameMapping.audio_file_id == audio_file_id,
    ).first()
    if mapping:
        return mapping.anonymized_filename

    audio_file = db.query(AudioFile).filter(AudioFile.id == audio_file_id).first()
    return audio_file.file_name if audio_file else str(audio_file_id)


def pair_groups_for_review(group_ids: list) -> dict:
    """
    Takes a list of group_ids and returns a dict:
    { annotator_group_id : reviewer_group_id }

    Meaning: the reviewer_group will review the annotator_group's work.
    """
    total = len(group_ids)
    pairing = {}

    for i in range(total):
        annotator_group = group_ids[i]
        reviewer_group = group_ids[(i + 1) % total]
        pairing[annotator_group] = reviewer_group

    return pairing


def get_target_annotator_group_for_reviewer(reviewer_group_id: int, db: Session) -> int:
    """
    Returns the annotator group that this reviewer group is allowed to review.
    """
    all_groups = db.query(Participant.group_id).distinct().all()
    group_ids = sorted([g[0] for g in all_groups if g[0] is not None])

    if not group_ids:
        raise ValueError("No review groups found. Run distribution first.")

    pairing = pair_groups_for_review(group_ids)

    for annotator_group_id, assigned_reviewer_group_id in pairing.items():
        if assigned_reviewer_group_id == reviewer_group_id:
            return annotator_group_id

    raise ValueError("Could not determine which group this reviewer is allowed to review.")


def create_annotation_records(db: Session) -> int:
    """
    Creates pending annotation records for every participant
    for every file assigned to their group.
    Returns total number of annotation records created.
    """
    existing = db.query(Annotation).first()
    if existing:
        raise ValueError("Annotation records already exist.")

    participants = db.query(Participant).filter(Participant.group_id != None).all()
    if not participants:
        raise ValueError("Distribution has not been run yet. Run /admin/distribute first.")

    total = 0
    for participant in participants:
        files = db.query(AudioFile).filter(AudioFile.group_id == participant.group_id).all()

        for audio_file in files:
            annotation = Annotation(
                participant_id=participant.id,
                audio_file_id=audio_file.id,
                annotation_text=None,
                status="pending",
                final_score=None,
            )
            db.add(annotation)
            total += 1

    db.commit()
    return total


def submit_annotation(participant_id: int, audio_file_id: int, annotation_text: str, db: Session) -> dict:
    """
    Saves a participant's category annotation for a specific audio file.
    """
    annotation = db.query(Annotation).filter(
        Annotation.participant_id == participant_id,
        Annotation.audio_file_id == audio_file_id,
    ).first()

    if not annotation:
        raise ValueError(
            f"No annotation record found for participant {participant_id} "
            f"and audio file {audio_file_id}. "
            f"Make sure this file is assigned to this participant's group."
        )

    if annotation.status == "submitted":
        raise ValueError("This file has already been annotated. Cannot submit again.")

    category = normalize_annotation_category(annotation_text)

    annotation.annotation_text = category
    annotation.status = "submitted"
    db.commit()

    return {
        "annotation_id": annotation.id,
        "participant_id": participant_id,
        "audio_file_id": audio_file_id,
        "anonymous_file_id": get_anonymous_file_identifier(participant_id, audio_file_id, db),
        "annotation_category": category,
        "annotation_text": category,
        "status": "submitted",
    }


def get_review_queue(reviewer_id: int, db: Session) -> list:
    """
    Returns list of annotations that this participant needs to review.
    Only shows annotations from the paired group.
    Hides who made the annotation (blind review).
    """
    reviewer = db.query(Participant).filter(Participant.id == reviewer_id).first()
    if not reviewer:
        raise ValueError(f"Participant {reviewer_id} not found.")
    if reviewer.group_id is None:
        raise ValueError("Distribution has not been run yet.")

    annotator_group_id = get_target_annotator_group_for_reviewer(reviewer.group_id, db)

    annotations = db.query(Annotation).join(Participant).filter(
        Participant.group_id == annotator_group_id,
        Annotation.status == "submitted",
        Annotation.participant_id != reviewer_id,
    ).all()

    queue = []
    for ann in annotations:
        already_reviewed = db.query(Review).filter(
            Review.annotation_id == ann.id,
            Review.reviewer_id == reviewer_id,
        ).first()

        annotator_display_name = get_anonymous_file_identifier(ann.participant_id, ann.audio_file_id, db)

        queue.append(
            {
                "annotation_id": ann.id,
                "audio_file_id": ann.audio_file_id,
                "display_filename": annotator_display_name,
                "anonymous_file_identifier": annotator_display_name,
                "annotator_file_identifier": annotator_display_name,
                "annotation_category": ann.annotation_text,
                "annotation_text": ann.annotation_text,
                "already_reviewed": already_reviewed is not None,
                "your_score": already_reviewed.score if already_reviewed else None,
                "final_score": ann.final_score,
            }
        )

    return queue


def get_review_progress_summary(reviewer_id: int, db: Session) -> dict:
    """
    Returns review progress for a reviewer against their paired group.
    """
    reviewer = db.query(Participant).filter(Participant.id == reviewer_id).first()
    if not reviewer:
        raise ValueError(f"Participant {reviewer_id} not found.")
    if reviewer.group_id is None:
        raise ValueError("Distribution has not been run yet.")

    annotator_group_id = get_target_annotator_group_for_reviewer(reviewer.group_id, db)

    total_annotations_expected = db.query(Annotation).join(Participant).filter(
        Participant.group_id == annotator_group_id
    ).count()

    submitted_annotations = db.query(Annotation).join(Participant).filter(
        Participant.group_id == annotator_group_id,
        Annotation.status == "submitted",
    ).count()

    reviewed_by_this_reviewer = db.query(Review).join(Annotation).join(Participant).filter(
        Review.reviewer_id == reviewer_id,
        Participant.group_id == annotator_group_id,
    ).count()

    available_to_review_now = submitted_annotations
    remaining_to_be_submitted_by_paired_group = max(total_annotations_expected - submitted_annotations, 0)
    remaining_for_this_reviewer = max(available_to_review_now - reviewed_by_this_reviewer, 0)

    return {
        "reviewer_id": reviewer.id,
        "reviewer_name": reviewer.name,
        "reviewer_group_id": reviewer.group_id,
        "target_annotator_group_id": annotator_group_id,
        "total_annotations_expected": total_annotations_expected,
        "submitted_annotations_in_target_group": submitted_annotations,
        "available_to_review_now": available_to_review_now,
        "reviewed_by_this_reviewer": reviewed_by_this_reviewer,
        "remaining_for_this_reviewer": remaining_for_this_reviewer,
        "remaining_to_be_submitted_by_paired_group": remaining_to_be_submitted_by_paired_group,
    }


def submit_review(reviewer_id: int, annotation_id: int, score: int, db: Session) -> dict:
    """
    Saves a reviewer's score for a specific annotation.
    After all paired reviewers have scored, computes the average.
    """
    if score < MIN_REVIEW_SCORE or score > MAX_REVIEW_SCORE:
        raise ValueError(f"Score must be between {MIN_REVIEW_SCORE} and {MAX_REVIEW_SCORE}.")

    annotation = db.query(Annotation).filter(Annotation.id == annotation_id).first()
    if not annotation:
        raise ValueError(f"Annotation {annotation_id} not found.")
    if annotation.status != "submitted":
        raise ValueError("Cannot review an annotation that has not been submitted yet.")

    reviewer = db.query(Participant).filter(Participant.id == reviewer_id).first()
    if not reviewer:
        raise ValueError(f"Participant {reviewer_id} not found.")
    if reviewer.group_id is None:
        raise ValueError("Distribution has not been run yet.")

    allowed_annotator_group_id = get_target_annotator_group_for_reviewer(reviewer.group_id, db)
    annotator = db.query(Participant).filter(Participant.id == annotation.participant_id).first()

    if not annotator or annotator.group_id is None:
        raise ValueError("The annotation's participant is not assigned to a reviewable group.")

    if annotator.group_id != allowed_annotator_group_id:
        raise ValueError(
            f"Reviewer {reviewer_id} is in group {reviewer.group_id} and can only review "
            f"annotations from group {allowed_annotator_group_id}, not group {annotator.group_id}."
        )

    if annotation.participant_id == reviewer_id:
        raise ValueError("You cannot review your own annotation.")

    existing_review = db.query(Review).filter(
        Review.annotation_id == annotation_id,
        Review.reviewer_id == reviewer_id,
    ).first()
    if existing_review:
        raise ValueError("You have already reviewed this annotation.")

    review = Review(
        annotation_id=annotation_id,
        reviewer_id=reviewer_id,
        score=score,
        average_score=None,
    )
    db.add(review)
    db.commit()
    db.refresh(review)

    group_size = db.query(Participant).filter(Participant.group_id == reviewer.group_id).count()
    all_reviews = db.query(Review).filter(Review.annotation_id == annotation_id).all()

    response = {
        "review_id": review.id,
        "annotation_id": annotation_id,
        "reviewer_id": reviewer_id,
        "score": score,
        "total_reviews": len(all_reviews),
        "reviews_needed": group_size,
        "average_computed": False,
        "average_score": None,
        "final_score": None,
    }

    if len(all_reviews) >= group_size:
        all_scores = [r.score for r in all_reviews]
        avg = round(sum(all_scores) / len(all_scores), 2)

        for current_review in all_reviews:
            current_review.average_score = avg
        annotation.final_score = avg
        db.commit()

        response["average_computed"] = True
        response["average_score"] = avg
        response["final_score"] = avg

    return response


def get_participant_scores(participant_id: int, db: Session) -> dict:
    """
    Returns per-file final scores for an annotator and their summed total score.
    """
    participant = db.query(Participant).filter(Participant.id == participant_id).first()
    if not participant:
        raise ValueError(f"Participant {participant_id} not found.")

    annotations = db.query(Annotation).filter(
        Annotation.participant_id == participant_id,
        Annotation.status == "submitted",
    ).all()

    scores_detail = []
    scored_averages = []

    for ann in annotations:
        reviews = db.query(Review).filter(Review.annotation_id == ann.id).all()

        if ann.final_score is not None:
            avg = ann.final_score
            scored_averages.append(avg)
            scores_detail.append(
                {
                    "audio_file": ann.audio_file.file_name,
                    "anonymous_file_identifier": get_anonymous_file_identifier(participant_id, ann.audio_file_id, db),
                    "annotation_category": ann.annotation_text,
                    "annotation_text": ann.annotation_text,
                    "reviewer_scores": [r.score for r in reviews],
                    "average_score": avg,
                    "final_score": avg,
                }
            )
        else:
            scores_detail.append(
                {
                    "audio_file": ann.audio_file.file_name,
                    "anonymous_file_identifier": get_anonymous_file_identifier(participant_id, ann.audio_file_id, db),
                    "annotation_category": ann.annotation_text,
                    "annotation_text": ann.annotation_text,
                    "reviewer_scores": [r.score for r in reviews] if reviews else [],
                    "average_score": "not yet fully reviewed",
                    "final_score": None,
                }
            )

    total_score = round(sum(scored_averages), 2) if scored_averages else 0.0
    average_score_per_scored_file = round(total_score / len(scored_averages), 2) if scored_averages else None

    return {
        "participant_id": participant_id,
        "participant_name": participant.name,
        "total_files_annotated": len(annotations),
        "total_files_scored": len(scored_averages),
        "total_score": total_score,
        "cumulative_score": total_score,
        "average_score_per_file": average_score_per_scored_file,
        "scores": scores_detail,
    }
