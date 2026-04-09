# Audio Annotation Crowdsourcing API

This project is a FastAPI + SQLAlchemy backend for managing a small crowdsourcing workflow for audio annotation. It supports:

- grouping participants into teams of 3
- assigning audio files to each group
- generating per-participant anonymized filenames
- tracking annotation progress
- pairing groups for blind peer review
- collecting review scores and computing average quality scores

The project uses a local SQLite database (`annotation.db`) and is designed as a simple API-first prototype for annotation and review workflows.

## What The System Does

The workflow has three main stages:

1. Distribution
   The system divides participants into groups of 3, assigns each group a subset of audio files, and creates anonymized filenames for each participant-file pair.

2. Annotation
   Each participant annotates the files assigned to their group. The API tracks whether each annotation is still pending or already submitted.

3. Review
   One group reviews another group's submitted annotations. Reviews are blind at the API response level, and each annotation receives one score from each reviewer in the reviewing group. Once all expected scores are submitted, the system computes the average.

## Project Structure

`main.py`
Defines the FastAPI app and all HTTP routes.

`database.py`
Configures SQLAlchemy, creates the SQLite engine, and provides the `get_db()` dependency used by the API.

`models.py`
Defines the database schema for participants, audio files, anonymized mappings, annotations, and reviews.

`distributor.py`
Implements the distribution pipeline:

- validate participant count
- create groups of 3
- assign group IDs to participants
- assign files to groups
- generate anonymized filename mappings

`reviewer.py`
Implements the annotation and review logic:

- create annotation records
- submit annotations
- build review queues
- submit review scores
- compute participant scoring summaries

`dummy_database.py`
Creates tables, inserts sample participants, and loads 30 random audio filenames from the local `audios` folder for testing.

`annotation.db`
SQLite database file created in the project directory.

## Tech Stack

- Python
- FastAPI
- SQLAlchemy ORM
- Pydantic
- SQLite

## Database Schema

The project uses five main tables.

### 1. `participants`

Stores the people using the platform.

Fields:

- `id`: primary key
- `name`: participant name
- `email`: unique email
- `group_id`: group assigned during distribution, `NULL` before distribution

### 2. `audio_files`

Stores the original audio filenames.

Fields:

- `id`: primary key
- `file_name`: original file name
- `group_id`: group assigned during distribution, `NULL` before distribution

### 3. `filename_mappings`

Stores the anonymized filename that a specific participant sees for a specific audio file.

Important behavior:

- one row exists for each `(participant, audio_file)` pair within the same group
- the same original audio file gets a different anonymized filename for different participants
- anonymized filenames are globally unique

Fields:

- `id`: primary key
- `participant_id`: FK to `participants`
- `audio_file_id`: FK to `audio_files`
- `anonymized_filename`: UUID-based randomized filename with original extension preserved

### 4. `annotations`

Tracks annotation tasks and submitted annotation text.

Fields:

- `id`: primary key
- `participant_id`: FK to `participants`
- `audio_file_id`: FK to `audio_files`
- `annotation_text`: annotation content
- `status`: `"pending"` or `"submitted"`

### 5. `reviews`

Stores scores given by reviewers to annotations.

Fields:

- `id`: primary key
- `annotation_id`: FK to `annotations`
- `reviewer_id`: FK to `participants`
- `score`: integer score, only `1`, `3`, or `5`
- `average_score`: computed once all required reviewers have submitted

## Core Workflow

### Phase 1: Distribution

The distribution pipeline is triggered by `POST /admin/distribute`.

It performs the following steps:

1. Validate that the participant count is a non-zero multiple of 3.
2. Create groups of exactly 3 participants each.
3. Assign a `group_id` to every participant.
4. Split audio files across groups as evenly as possible.
5. Create anonymized filename mappings for every participant-file pair in the same group.

Distribution rules:

- participants must be divisible by 3
- files are split evenly across groups
- leftover files are assigned one by one to the earliest groups
- distribution can only be run once unless reset first

### Phase 2: Annotation

After distribution, the admin calls `POST /admin/create-annotations`.

This creates one annotation task per `(participant, audio_file)` pair for each participant's own group files. All new records start with:

- `annotation_text = null`
- `status = "pending"`

Participants then:

- fetch their annotation queue
- submit annotation text for each file
- move those records from `pending` to `submitted`

### Phase 3: Review

Groups review another group's submitted annotations.

Review pairing logic:

- if the number of groups is even, groups are paired in swaps
- if the number of groups is odd, groups review in a round-robin loop

Examples:

- 2 groups: `1 -> 2`, `2 -> 1`
- 3 groups: `1 -> 2`, `2 -> 3`, `3 -> 1`

Within the assigned review relationship:

- a reviewer sees submitted annotations from the paired group
- the annotator identity is hidden in queue responses
- a reviewer cannot review their own annotation
- a reviewer can score the same annotation only once

When all members of the reviewing group have scored an annotation, the average is computed and written to all review rows for that annotation.

## API Endpoints

## General Routes

### `GET /`

Health check endpoint.

Response:

```json
{
  "message": "Annotation API is running."
}
```

### `GET /participants`

Returns all participants and their current `group_id`.

### `GET /audio-files`

Returns all audio files and their current `group_id`.

## Distribution And Admin Routes

### `POST /admin/distribute`

Runs the full distribution pipeline.

Success response includes:

- total participants
- total groups
- total audio files
- total anonymized mappings
- per-group summary with members and file ranges

Possible failure cases:

- no participants in database
- participant count is not divisible by 3
- no audio files in database
- distribution already ran earlier

### `GET /admin/mappings`

Returns all filename mappings, including:

- participant
- original filename
- anonymized filename

This is effectively an admin-side audit table for anonymization.

### `GET /admin/lookup/{anonymized_filename}`

Reverse lookup for an anonymized filename.

Useful when an admin needs to identify:

- original filename
- participant who saw that anonymized name
- participant group

### `POST /admin/reset`

Resets the distribution state by:

- deleting all rows from `filename_mappings`
- clearing `group_id` from `participants`
- clearing `group_id` from `audio_files`

Important note:

This route does not clear `annotations` or `reviews`. It only resets group assignments and filename mappings.

### `POST /admin/create-annotations`

Creates annotation task records after distribution.

This must be run before participants can submit annotations through the API.

## Participant Annotation Routes

### `GET /participant/{participant_id}/files`

Returns the participant's assigned files using only anonymized filenames.

This simulates the participant-facing queue while hiding original filenames.

### `GET /participant/{participant_id}/annotations`

Returns the participant's annotation queue split into:

- `pending`
- `submitted`

Each item includes:

- `annotation_id`
- `audio_file_id`
- `display_filename`
- `annotation_text`
- `status`

### `POST /annotation/submit`

Submits annotation text for one assigned file.

Request body:

```json
{
  "participant_id": 1,
  "audio_file_id": 1,
  "annotation_text": "Speaker says hello and introduces the topic."
}
```

Rules enforced:

- the annotation record must exist
- the file must belong to that participant's assigned workload
- a submitted annotation cannot be submitted again

## Review Routes

### `GET /participant/{reviewer_id}/review-queue`

Returns all annotations this reviewer should score based on group pairing.

Each queue item includes:

- `annotation_id`
- `audio_file_id`
- `display_filename`
- `annotation_text`
- `already_reviewed`
- `your_score`

Behavior:

- only submitted annotations are included
- the annotator identity is hidden
- the reviewer never sees their own annotation in the queue

### `POST /review/submit`

Submits one review score.

Request body:

```json
{
  "reviewer_id": 4,
  "annotation_id": 7,
  "score": 5
}
```

Allowed scores:

- `5` = Green
- `3` = Orange
- `1` = Red

Rules enforced:

- annotation must exist
- annotation must already be submitted
- reviewer cannot score their own annotation
- reviewer cannot review the same annotation twice

After enough reviews are collected, the response includes the computed average.

### `GET /participant/{participant_id}/scores`

Returns a participant-level scoring summary, including:

- all submitted annotations by that participant
- reviewer scores per annotation
- average score per annotation when available
- cumulative average across fully scored annotations

### `GET /admin/reviews`

Returns all review rows in the database with:

- reviewer name
- annotation id
- numeric score
- color label
- average score if available

## Typical End-To-End Usage

For a fresh local run, the expected sequence is:

1. Create tables and sample data.
2. Start the FastAPI server.
3. Run distribution.
4. Create annotation records.
5. Let participants fetch queues and submit annotations.
6. Let participants fetch review queues and submit review scores.
7. Retrieve participant scores and admin review summaries.

## Local Setup

Create a virtual environment and install the dependencies you need:

```bash
pip install -r requirements.txt
```

Initialize the database with dummy data:

```bash
python dummy_database.py
```

This script:
- creates the tables
- inserts 6 sample participants
- randomly selects 30 files from the local `audios` folder and stores their filenames in the database

Start the API server:

```bash
uvicorn main:app --reload
```

Start the Streamlit UI in a second terminal:

```bash
streamlit run streamlit_app.py
```

Open the interactive API docs:

- `http://127.0.0.1:8000/docs`
- `http://127.0.0.1:8000/redoc`

Open the Streamlit UI:

- `http://localhost:8501`

## Example Testing Flow

### 1. Run distribution

```bash
curl -X POST http://127.0.0.1:8000/admin/distribute
```

### 2. Create annotation records

```bash
curl -X POST http://127.0.0.1:8000/admin/create-annotations
```

### 3. Check a participant's annotation queue

```bash
curl http://127.0.0.1:8000/participant/1/annotations
```

### 4. Submit an annotation

```bash
curl -X POST http://127.0.0.1:8000/annotation/submit \
  -H "Content-Type: application/json" \
  -d "{\"participant_id\":1,\"audio_file_id\":1,\"annotation_text\":\"Sample annotation\"}"
```

### 5. Check review queue

```bash
curl http://127.0.0.1:8000/participant/4/review-queue
```

### 6. Submit a review

```bash
curl -X POST http://127.0.0.1:8000/review/submit \
  -H "Content-Type: application/json" \
  -d "{\"reviewer_id\":4,\"annotation_id\":1,\"score\":5}"
```

### 7. Get participant score summary

```bash
curl http://127.0.0.1:8000/participant/1/scores
```

## Business Rules Captured In Code

The current implementation encodes these main rules:

- participants must be grouped in sets of 3
- distribution cannot be rerun unless reset first
- every participant annotates the files assigned to their own group
- each participant sees anonymized filenames instead of original filenames
- review happens across groups, not within the same annotation assignment flow
- self-review is blocked
- duplicate review is blocked
- only scores `1`, `3`, and `5` are accepted
- averages are calculated only after all expected reviewers submit

## Current Limitations And Design Notes

This project is a good prototype, but there are some practical limitations worth knowing:

- there is no authentication or role-based authorization
- admin-only routes are not protected
- `POST /admin/reset` does not clear annotations or reviews, only mappings and group assignments
- no migration framework is included; table creation relies on `Base.metadata.create_all(...)`
- no automated tests are included
- participant grouping is based on existing database order, with no shuffling or balancing logic
- file distribution is deterministic and based on list order from the database
- average score uses the current reviewer group size, so the logic assumes review groups are stable and complete

## Suggested Improvements

- add authentication for admin and participant roles
- add Alembic for schema migrations
- add a `requirements.txt` or `pyproject.toml`
- add automated tests for distribution, annotation, and review logic
- add uniqueness constraints for `(participant_id, audio_file_id)` in `annotations`
- add uniqueness constraints for `(reviewer_id, annotation_id)` in `reviews`
- add status validation with enums instead of free-form strings
- add pagination and filtering for admin endpoints
- add file upload and audio metadata support

## Summary

This codebase implements a complete mini-workflow for blind audio annotation and peer review:

- admins prepare participants and audio files
- the system groups participants and assigns files
- participants annotate anonymized items
- other groups review the submissions
- the system computes final scores for each participant's work

For a prototype or academic/demo use case, it already covers the full lifecycle from task assignment to evaluation.
