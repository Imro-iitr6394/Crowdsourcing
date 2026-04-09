import uuid
from sqlalchemy.orm import Session
from models import Participant, AudioFile, FilenameMapping


# ─────────────────────────────────────────────────────────────────
# STEP 1 — Validate participant count
# Participants must be divisible by 3.
# If not, raise an error with a clear message.
# ─────────────────────────────────────────────────────────────────
def validate_participant_count(participants: list) -> None:
    total = len(participants)
    if total == 0:
        raise ValueError("No participants found in the database.")
    if total < 3:
        raise ValueError(f"At least 3 participants are required to create groups. Current count: {total}.")


# ─────────────────────────────────────────────────────────────────
# STEP 2 — Divide participants into groups of 3
# Returns a dict: { group_id: [participant, participant, participant] }
#
# Example with 6 participants:
#   { 1: [Alice, Bob, Carol], 2: [Dave, Eve, Frank] }
# ─────────────────────────────────────────────────────────────────
def create_groups(participants: list) -> dict:
    groups = {}
    total_participants = len(participants)
    total_groups = total_participants // 3
    remainder = total_participants % 3

    if total_groups == 0:
        raise ValueError("At least one full group of 3 participants is required.")

    group_sizes = [3] * total_groups

    if remainder >= 1:
        group_sizes[0] += 1
    if remainder == 2:
        if total_groups < 2:
            raise ValueError(
                "At least 6 participants are required to place one excess participant in group 1 and one in group 2."
            )
        group_sizes[1] += 1

    participant_index = 0
    for group_id, group_size in enumerate(group_sizes, start=1):
        group_members = participants[participant_index : participant_index + group_size]
        groups[group_id] = group_members
        participant_index += group_size

    return groups


# ─────────────────────────────────────────────────────────────────
# STEP 3 — Assign group_id to each participant in Table A
# Updates the group_id column for every participant row.
# ─────────────────────────────────────────────────────────────────
def assign_group_to_participants(groups: dict, db: Session) -> None:
    for group_id, members in groups.items():
        for participant in members:
            participant.group_id = group_id  # update the column

    db.commit()
    print("Group IDs assigned to all participants.")


# ─────────────────────────────────────────────────────────────────
# STEP 4 — Split audio files across groups and assign group_id
#
# Formula: files_per_group = total_files // total_groups
# Remainder files (if any) go one-by-one to the first N groups.
#
# Example: 30 files, 2 groups → 15 files each. No remainder.
# Example: 31 files, 2 groups → group 1 gets 16, group 2 gets 15.
# ─────────────────────────────────────────────────────────────────
def assign_files_to_groups(audio_files: list, groups: dict, db: Session) -> dict:
    total_files  = len(audio_files)
    total_groups = len(groups)

    if total_files == 0:
        raise ValueError("No audio files found in the database.")

    files_per_group = total_files // total_groups
    remainder       = total_files % total_groups  # leftover files after even split

    group_file_map = {}  # { group_id: [audio_file, audio_file, ...] }
    file_index = 0

    for i, group_id in enumerate(groups.keys()):
        # Give one extra file to the first `remainder` groups
        extra = 1 if i < remainder else 0
        count = files_per_group + extra

        # Slice the correct chunk of files for this group
        assigned_files = audio_files[file_index : file_index + count]
        file_index += count

        # Save to our map
        group_file_map[group_id] = assigned_files

        # Update group_id column in Table B for each file
        for audio_file in assigned_files:
            audio_file.group_id = group_id

    db.commit()
    print(f"Audio files distributed across {total_groups} groups.")

    # Print summary for clarity
    for group_id, files in group_file_map.items():
        print(f"  Group {group_id} → {len(files)} files "
              f"({files[0].file_name} to {files[-1].file_name})")

    return group_file_map


# ─────────────────────────────────────────────────────────────────
# STEP 5 — Generate anonymized filenames (Table F)
#
# For every (participant, audio_file) pair in the same group:
#   → generate a unique UUID-based filename
#   → save it to FilenameMapping table
#
# So if Group 1 has 3 members and 15 files:
#   → 3 × 15 = 45 rows inserted into filename_mappings
#
# Each participant sees a DIFFERENT random name for the same file.
# ─────────────────────────────────────────────────────────────────
def generate_filename_mappings(groups: dict, group_file_map: dict, db: Session) -> None:
    total_mappings = 0

    for group_id, members in groups.items():
        files_for_group = group_file_map[group_id]

        for participant in members:
            for audio_file in files_for_group:

                # Get the original file extension (e.g. .wav)
                original_name = audio_file.file_name
                extension = original_name.rsplit(".", 1)[-1] if "." in original_name else "wav"

                # Generate a unique random filename using UUID4
                random_name = f"{uuid.uuid4()}.{extension}"

                # Create the mapping row
                mapping = FilenameMapping(
                    participant_id      = participant.id,
                    audio_file_id       = audio_file.id,
                    anonymized_filename = random_name
                )
                db.add(mapping)
                total_mappings += 1

    db.commit()
    print(f"Generated {total_mappings} filename mappings in Table F.")


# ─────────────────────────────────────────────────────────────────
# MASTER FUNCTION — Run the full distribution pipeline
#
# Call this one function from your FastAPI route.
# It runs all 5 steps in order.
# ─────────────────────────────────────────────────────────────────
def run_distribution(db: Session) -> dict:

    # Guard: prevent running distribution twice
    already_run = db.query(Participant).filter(Participant.group_id != None).first()
    if already_run:
        raise ValueError(
            "Distribution has already been run. "
            "Reset group_id fields before running again."
        )

    # Fetch all data from DB
    participants = db.query(Participant).all()
    audio_files  = db.query(AudioFile).all()

    print(f"\nStarting distribution for {len(participants)} participants and {len(audio_files)} files...")

    # Step 1 — Validate
    validate_participant_count(participants)

    # Step 2 — Create groups
    groups = create_groups(participants)
    print(f"Created {len(groups)} groups.")

    # Step 3 — Assign group_id to participants (update Table A)
    assign_group_to_participants(groups, db)

    # Step 4 — Assign files to groups (update Table B)
    group_file_map = assign_files_to_groups(audio_files, groups, db)

    # Step 5 — Generate anonymized filenames (populate Table F)
    generate_filename_mappings(groups, group_file_map, db)

    # Build a summary to return as API response
    summary = {
        "status"          : "success",
        "total_participants": len(participants),
        "total_groups"    : len(groups),
        "total_audio_files": len(audio_files),
        "total_mappings"  : sum(len(m) * len(groups[gid]) for gid, m in group_file_map.items()),
        "groups"          : {
            str(gid): {
                "members"    : [p.name for p in members],
                "files_count": len(group_file_map[gid]),
                "first_file" : group_file_map[gid][0].file_name,
                "last_file"  : group_file_map[gid][-1].file_name,
            }
            for gid, members in groups.items()
        }
    }

    return summary
