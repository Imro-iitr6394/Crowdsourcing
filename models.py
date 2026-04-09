from sqlalchemy import Column, Integer, String, ForeignKey, Float
from sqlalchemy.orm import relationship
from database import Base


# ─────────────────────────────────────────────
# TABLE A — Participants
# Original table. We ADD group_id column here.
# group_id is NULL until distribution is run.
# ─────────────────────────────────────────────
class Participant(Base):
    __tablename__ = "participants"

    id       = Column(Integer, primary_key=True, index=True)
    name     = Column(String, nullable=False)
    email    = Column(String, unique=True, nullable=False)
    group_id = Column(Integer, nullable=True)  # assigned during distribution

    # Relationships (makes querying easier later)
    mappings = relationship("FilenameMapping", back_populates="participant")


# ─────────────────────────────────────────────
# TABLE B — Audio Files
# Original table. We ADD group_id column here.
# group_id is NULL until distribution is run.
# ─────────────────────────────────────────────
class AudioFile(Base):
    __tablename__ = "audio_files"

    id        = Column(Integer, primary_key=True, index=True)
    file_name = Column(String, nullable=False)
    group_id  = Column(Integer, nullable=True)  # assigned during distribution

    # Relationships
    mappings = relationship("FilenameMapping", back_populates="audio_file")


# ─────────────────────────────────────────────
# TABLE F — Filename Mapping
# New table. Connects participant + audio file
# with an anonymized random filename.
# One row per (participant, audio_file) pair.
# ─────────────────────────────────────────────
class FilenameMapping(Base):
    __tablename__ = "filename_mappings"

    id                   = Column(Integer, primary_key=True, index=True)
    participant_id       = Column(Integer, ForeignKey("participants.id"), nullable=False)
    audio_file_id        = Column(Integer, ForeignKey("audio_files.id"), nullable=False)
    anonymized_filename  = Column(String, unique=True, nullable=False)

    # Relationships — lets us do mapping.participant.name or mapping.audio_file.file_name
    participant = relationship("Participant", back_populates="mappings")
    audio_file  = relationship("AudioFile",  back_populates="mappings")


# ─────────────────────────────────────────────
# TABLE G — Annotations
# Stores what a participant annotated for a file.
# One row per (participant, audio_file) pair.
# status: 'pending' → participant has not annotated yet
#         'submitted' → participant has submitted annotation
# ─────────────────────────────────────────────
class Annotation(Base):
    __tablename__ = "annotations"

    id             = Column(Integer, primary_key=True, index=True)
    participant_id = Column(Integer, ForeignKey("participants.id"), nullable=False)
    audio_file_id  = Column(Integer, ForeignKey("audio_files.id"), nullable=False)
    annotation_text= Column(String, nullable=True)   # what they wrote/labeled
    status         = Column(String, default="pending")  # 'pending' or 'submitted'
    final_score    = Column(Float, nullable=True)    # averaged reviewer score for this annotation

    # Relationships
    participant = relationship("Participant")
    audio_file  = relationship("AudioFile")
    reviews     = relationship("Review", back_populates="annotation")


# ─────────────────────────────────────────────
# TABLE H — Reviews
# Stores the score a reviewer gave to one annotation.
# One row per (reviewer, annotation) pair.
# score: integer reviewer rating from 1 through 5
# ─────────────────────────────────────────────
class Review(Base):
    __tablename__ = "reviews"

    id            = Column(Integer, primary_key=True, index=True)
    annotation_id = Column(Integer, ForeignKey("annotations.id"), nullable=False)
    reviewer_id   = Column(Integer, ForeignKey("participants.id"), nullable=False)
    score         = Column(Integer, nullable=False)   # reviewer rating from 1 to 5
    average_score = Column(Float,   nullable=True)    # filled once all required reviewers score

    # Relationships
    annotation = relationship("Annotation", back_populates="reviews")
    reviewer   = relationship("Participant", foreign_keys=[reviewer_id])
