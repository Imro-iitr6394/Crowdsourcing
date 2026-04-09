import json
from typing import Any

import requests
import streamlit as st


ANNOTATION_CATEGORIES = ["Normal", "Murmur", "Noisy"]
REVIEW_SCORES = [1, 2, 3, 4, 5]


st.set_page_config(
    page_title="Audio Annotation Dashboard",
    page_icon="A",
    layout="wide",
)


def call_api(method: str, base_url: str, path: str, payload: dict[str, Any] | None = None) -> tuple[bool, Any]:
    url = f"{base_url.rstrip('/')}{path}"
    try:
        response = requests.request(method=method, url=url, json=payload, timeout=20)
    except requests.RequestException as exc:
        return False, f"Request failed: {exc}"

    try:
        data = response.json()
    except ValueError:
        data = response.text

    if response.ok:
        return True, data

    if isinstance(data, dict) and "detail" in data:
        return False, data["detail"]
    return False, data


def fetch_audio_bytes(base_url: str, path: str) -> tuple[bool, bytes | str]:
    url = f"{base_url.rstrip('/')}{path}"
    try:
        response = requests.get(url, timeout=30)
    except requests.RequestException as exc:
        return False, f"Request failed: {exc}"

    if response.ok:
        return True, response.content

    try:
        data = response.json()
        if isinstance(data, dict) and "detail" in data:
            return False, data["detail"]
    except ValueError:
        pass
    return False, response.text


def show_result(success: bool, result: Any) -> None:
    if success:
        st.success("Request completed successfully.")
        if isinstance(result, (dict, list)):
            st.json(result)
        else:
            st.write(result)
    else:
        st.error(str(result))


def participant_options(base_url: str) -> list[dict[str, Any]]:
    success, data = call_api("GET", base_url, "/participants")
    if success and isinstance(data, list):
        return data
    return []


def participant_label(participant: dict[str, Any]) -> str:
    group_label = f"Group {participant['group_id']}" if participant.get("group_id") is not None else "No group"
    return f"{participant['id']} - {participant['name']} ({group_label})"


def queue_item_label(item: dict[str, Any]) -> str:
    category = item.get("annotation_category") or "Pending"
    return f"{item['display_filename']} ({category})"


def set_flash(key: str, success: bool, result: Any) -> None:
    st.session_state[key] = {"success": success, "result": result}


def show_flash(key: str) -> None:
    flash = st.session_state.pop(key, None)
    if not flash:
        return

    success = flash["success"]
    result = flash["result"]
    if success:
        if isinstance(result, dict) and result.get("status") == "opened":
            st.success(f"Opened {result['anonymous_file_identifier']} in Audacity.")
        elif isinstance(result, dict) and result.get("annotation_category"):
            st.success(
                f"Saved {result['anonymous_file_id']} as {result['annotation_category']}."
            )
        elif isinstance(result, dict) and "score" in result:
            st.success(f"Saved rating {result['score']}/5.")
        else:
            st.success("Action completed successfully.")
    else:
        st.error(str(result))


def render_admin_section(base_url: str) -> None:
    st.subheader("Admin Controls")

    col1, col2, col3 = st.columns(3)
    with col1:
        if st.button("Run Distribution", use_container_width=True):
            show_result(*call_api("POST", base_url, "/admin/distribute"))
    with col2:
        if st.button("Create Annotation Records", use_container_width=True):
            show_result(*call_api("POST", base_url, "/admin/create-annotations"))
    with col3:
        if st.button("Reset Distribution", use_container_width=True):
            show_result(*call_api("POST", base_url, "/admin/reset"))

    st.markdown("### Admin Reports")
    report_col1, report_col2, report_col3 = st.columns(3)

    with report_col1:
        if st.button("Show Participants", use_container_width=True):
            show_result(*call_api("GET", base_url, "/participants"))
        if st.button("Show Mappings", use_container_width=True):
            show_result(*call_api("GET", base_url, "/admin/mappings"))

    with report_col2:
        if st.button("Show Audio Files", use_container_width=True):
            show_result(*call_api("GET", base_url, "/audio-files"))
        if st.button("Show Reviews", use_container_width=True):
            show_result(*call_api("GET", base_url, "/admin/reviews"))

    with report_col3:
        lookup_name = st.text_input("Lookup anonymized filename", key="lookup_name")
        if st.button("Reverse Lookup", use_container_width=True):
            if lookup_name.strip():
                show_result(*call_api("GET", base_url, f"/admin/lookup/{lookup_name.strip()}"))
            else:
                st.warning("Enter an anonymized filename first.")


def render_annotation_section(base_url: str, participants: list[dict[str, Any]]) -> None:
    st.subheader("Participant Annotation")
    annotators = [participant for participant in participants if participant.get("group_id") is not None]
    if not annotators:
        st.info("Run distribution first so annotators receive audio files.")
        return

    show_flash("annotation_flash")

    selected = st.selectbox(
        "Choose annotator",
        annotators,
        format_func=participant_label,
        key="annotation_participant",
    )
    participant_id = selected["id"]

    queue_success, queue_result = call_api("GET", base_url, f"/participant/{participant_id}/annotations")
    if not queue_success or not isinstance(queue_result, dict):
        st.error(str(queue_result))
        return

    metric_col1, metric_col2, metric_col3 = st.columns(3)
    with metric_col1:
        st.metric("Pending", queue_result["pending_count"])
    with metric_col2:
        st.metric("Submitted", queue_result["submitted_count"])
    with metric_col3:
        st.metric("Allowed Categories", len(queue_result.get("allowed_categories", ANNOTATION_CATEGORIES)))

    pending_items = queue_result.get("pending", [])
    submitted_items = queue_result.get("submitted", [])

    if pending_items:
        selected_item = st.selectbox(
            "Choose assigned audio",
            pending_items,
            format_func=queue_item_label,
            key=f"annotation_audio_picker_{participant_id}",
        )

        audio_success, audio_result = fetch_audio_bytes(
            base_url,
            f"/participant/{participant_id}/audio/{selected_item['audio_file_id']}",
        )
        if audio_success:
            st.audio(audio_result, format="audio/mp3")
        else:
            st.warning(str(audio_result))

        category = st.radio(
            "Annotation category",
            queue_result.get("allowed_categories", ANNOTATION_CATEGORIES),
            horizontal=True,
            key=f"annotation_category_{participant_id}_{selected_item['annotation_id']}",
        )

        if st.button("Submit Category", key=f"submit_annotation_{participant_id}", use_container_width=True):
            success, result = call_api(
                "POST",
                base_url,
                "/annotation/submit",
                {
                    "participant_id": participant_id,
                    "audio_file_id": selected_item["audio_file_id"],
                    "annotation_text": category,
                },
            )
            set_flash("annotation_flash", success, result)
            st.rerun()
    else:
        st.success("All assigned files for this annotator have already been categorized.")

    if submitted_items:
        st.markdown("### Submitted Categories")
        st.dataframe(
            [
                {
                    "Anonymous File": item["display_filename"],
                    "Category": item["annotation_category"],
                    "Final Score": item["final_score"],
                }
                for item in submitted_items
            ],
            use_container_width=True,
            hide_index=True,
        )


def render_reviewer_panel(base_url: str, reviewer: dict[str, Any]) -> None:
    reviewer_id = reviewer["id"]
    show_flash(f"review_flash_{reviewer_id}")

    progress_success, progress_result = call_api("GET", base_url, f"/participant/{reviewer_id}/review-progress")
    queue_success, queue_result = call_api("GET", base_url, f"/participant/{reviewer_id}/review-queue")

    if progress_success and isinstance(progress_result, dict):
        metric_col1, metric_col2, metric_col3, metric_col4 = st.columns(4)
        with metric_col1:
            st.metric("Reviewer Group", progress_result["reviewer_group_id"])
        with metric_col2:
            st.metric("Target Group", progress_result["target_annotator_group_id"])
        with metric_col3:
            st.metric("Available Now", progress_result["available_to_review_now"])
        with metric_col4:
            st.metric("Reviewed", progress_result["reviewed_by_this_reviewer"])

        expected = progress_result["total_annotations_expected"]
        available = progress_result["available_to_review_now"]
        progress_value = (available / expected) if expected else 0.0
        st.progress(progress_value, text=f"Ready for review: {available} / {expected}")
    else:
        st.warning(str(progress_result))

    if not queue_success or not isinstance(queue_result, dict):
        st.warning(str(queue_result))
        return

    queue_items = queue_result.get("queue", [])
    if not queue_items:
        st.info("No submitted audio is waiting for this reviewer yet.")
        return

    st.caption("Click any anonymous file below to open it directly in Audacity.")
    selected_key = f"selected_review_item_{reviewer_id}"
    selected_id = st.session_state.get(selected_key)
    if selected_id is None:
        st.session_state[selected_key] = queue_items[0]["annotation_id"]
        selected_id = queue_items[0]["annotation_id"]

    with st.container(height=300):
        for item in queue_items:
            status = f"Rated {item['your_score']}/5" if item["already_reviewed"] else "Awaiting rating"
            label = f"{item['display_filename']} | {item['annotation_category']} | {status}"
            if st.button(label, key=f"open_review_item_{reviewer_id}_{item['annotation_id']}", use_container_width=True):
                st.session_state[selected_key] = item["annotation_id"]
                success, result = call_api(
                    "POST",
                    base_url,
                    f"/participant/{reviewer_id}/review-audio/{item['annotation_id']}/open-in-audacity",
                )
                set_flash(f"review_flash_{reviewer_id}", success, result)
                st.rerun()

    selected_item = next(
        (item for item in queue_items if item["annotation_id"] == st.session_state[selected_key]),
        queue_items[0],
    )

    st.markdown("### Selected Review Item")
    info_col1, info_col2 = st.columns([2, 1])
    with info_col1:
        st.write(f"Anonymous file: `{selected_item['display_filename']}`")
        st.write(f"Annotator category: `{selected_item['annotation_category']}`")
        if selected_item["final_score"] is not None:
            st.write(f"Current final average: `{selected_item['final_score']}`")
    with info_col2:
        if st.button("Open Again in Audacity", key=f"reopen_{reviewer_id}_{selected_item['annotation_id']}", use_container_width=True):
            success, result = call_api(
                "POST",
                base_url,
                f"/participant/{reviewer_id}/review-audio/{selected_item['annotation_id']}/open-in-audacity",
            )
            set_flash(f"review_flash_{reviewer_id}", success, result)
            st.rerun()

    audio_success, audio_result = fetch_audio_bytes(
        base_url,
        f"/participant/{reviewer_id}/review-audio/{selected_item['annotation_id']}",
    )
    if audio_success:
        st.audio(audio_result, format="audio/mp3")
    else:
        st.warning(str(audio_result))

    default_score = selected_item["your_score"] if selected_item["your_score"] in REVIEW_SCORES else 3
    selected_score = st.select_slider(
        "Rate this file",
        options=REVIEW_SCORES,
        value=default_score,
        key=f"review_score_{reviewer_id}_{selected_item['annotation_id']}",
    )

    if selected_item["already_reviewed"]:
        st.info(f"You already rated this file {selected_item['your_score']}/5.")

    if st.button(
        "Submit Rating",
        key=f"submit_review_{reviewer_id}_{selected_item['annotation_id']}",
        use_container_width=True,
        disabled=selected_item["already_reviewed"],
    ):
        success, result = call_api(
            "POST",
            base_url,
            "/review/submit",
            {
                "reviewer_id": reviewer_id,
                "annotation_id": selected_item["annotation_id"],
                "score": int(selected_score),
            },
        )
        set_flash(f"review_flash_{reviewer_id}", success, result)
        st.rerun()


def render_review_section(base_url: str, participants: list[dict[str, Any]]) -> None:
    st.subheader("Reviewer Workspace")
    reviewers = [participant for participant in participants if participant.get("group_id") is not None]
    if not reviewers:
        st.info("Run distribution first so review groups can be assigned.")
        return

    st.caption("Each reviewer has a dedicated panel with a scrollable queue of anonymous files.")
    for reviewer in reviewers:
        with st.expander(participant_label(reviewer), expanded=False):
            render_reviewer_panel(base_url, reviewer)


def render_scores_section(base_url: str, participants: list[dict[str, Any]]) -> None:
    st.subheader("Annotator Performance")
    annotators = [participant for participant in participants if participant.get("group_id") is not None]
    if not annotators:
        st.info("No annotator scores are available until distribution and submissions happen.")
        return

    leaderboard = []
    for annotator in annotators:
        success, result = call_api("GET", base_url, f"/participant/{annotator['id']}/scores")
        if success and isinstance(result, dict):
            leaderboard.append(
                {
                    "Annotator": result["participant_name"],
                    "Files Annotated": result["total_files_annotated"],
                    "Files Scored": result["total_files_scored"],
                    "Total Score": result["total_score"],
                    "Average Per Scored File": result["average_score_per_file"],
                }
            )

    if leaderboard:
        st.dataframe(leaderboard, use_container_width=True, hide_index=True)

    selected = st.selectbox(
        "Choose annotator for score details",
        annotators,
        format_func=participant_label,
        key="scores_participant",
    )
    if st.button("Show Detailed Score Summary", use_container_width=True):
        show_result(*call_api("GET", base_url, f"/participant/{selected['id']}/scores"))


def main() -> None:
    st.title("Audio Annotation Crowdsourcing UI")
    st.caption("Streamlit frontend connected to your FastAPI backend.")

    with st.sidebar:
        st.header("API Connection")
        base_url = st.text_input("FastAPI base URL", value="http://127.0.0.1:8000")

        if st.button("Health Check", use_container_width=True):
            show_result(*call_api("GET", base_url, "/"))

        st.markdown("### Quick Start")
        st.code("uvicorn main:app --reload", language="bash")
        st.code("streamlit run streamlit_app.py", language="bash")
        st.caption("Set `AUDACITY_PATH` if Audacity is not on PATH or not installed in the default Windows folder.")

    participants = participant_options(base_url)

    admin_tab, annotation_tab, review_tab, scores_tab, raw_tab = st.tabs(
        ["Admin", "Annotate", "Review", "Scores", "Raw API"]
    )

    with admin_tab:
        render_admin_section(base_url)

    with annotation_tab:
        render_annotation_section(base_url, participants)

    with review_tab:
        render_review_section(base_url, participants)

    with scores_tab:
        render_scores_section(base_url, participants)

    with raw_tab:
        st.subheader("Raw API Request Helper")
        method = st.selectbox("Method", ["GET", "POST"])
        path = st.text_input("Path", value="/participants")
        body_text = st.text_area("JSON body", value="{}", height=180)

        if st.button("Send Raw Request", use_container_width=True):
            payload = None
            if method == "POST":
                try:
                    payload = json.loads(body_text) if body_text.strip() else {}
                except json.JSONDecodeError as exc:
                    st.error(f"Invalid JSON body: {exc}")
                    return
            show_result(*call_api(method, base_url, path, payload))


if __name__ == "__main__":
    main()
