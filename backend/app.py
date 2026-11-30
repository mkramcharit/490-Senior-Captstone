# TREKMARK LANDMARK RECOGNITION API
# This module defines a FastAPI application that takes an uploaded image,
# performs landmark recognition, looks up the recognized landmark in PostgreSQL,
# and responds with scores for the recognition along with the data for that record.
# Additionally, if a frontend has been built, this application also serves that.
# This module has its own application and recognition process, and if executed,
# this module's application must be chosen as the server to run.

# STANDARD LIBRARY IMPORTS
# lru_cache is used to store a successfully returned recognition pipeline so
# that it can be used in other requests instead of loading it each time
# a recognition is needed.
# BytesIO is used to convert uploaded bytes into a file-like object so that
# Pillow can read it.
# logging is used to record errors encountered during operation without
# exposing those details to users.
# math provides isfinite() to reject prediction scores that are infinite or NaN.
# os is used to read from environment variables.
# Path can be used to create a path relative to the repository or an absolute path
# based on a configuration file.
# Lock is used to allow access to prediction within this Python process.

from functools import lru_cache
from io import BytesIO
import logging
import math
import os
from pathlib import Path
from threading import Lock

# THIRD-PARTY IMPORTS
# load_dotenv is used to read local environment variables from a .env file.
# FastAPI is used to define the API application and to define request handlers.
# File defines an argument named image that must be uploaded as a multipart file.
# UploadFile is used to define the uploaded file and the file object it uses.
# HTTPException is used to respond to clients with a specific status and message.
# StaticFiles is used to serve files from a built frontend production build.
# Pillow is used to open an image, check its size, and ensure the image data is
# accepted.
# UnidentifiedImageError is used to reject uploaded files that are not recognized
# as images by Pillow.
# psycopg is used to connect to PostgreSQL and to execute SQL with parameters.
# dict_row is used to return results from queries as a mapping with keys named
# after the columns.

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.staticfiles import StaticFiles
from PIL import Image, UnidentifiedImageError
import psycopg
from psycopg.rows import dict_row

# APPLICATION CONFIGURATION
# Find the current Python file and use its parent’s parent as the repository
# root.
# For a file at backend/app.py, this will resolve to the repository root.
# First load ROOT/.env before other functions that require configuration.
# By default, load_dotenv will not override environment variables already set in
# the process. This call does not explicitly load either .env.ml or backend/.env.
# Define the FastAPI application with the title Trekmark.
# Define a module-specific logger for warnings regarding recognition and
# database operations.
# Define MAX_UPLOAD_BYTES to read no more than ten MiB from the uploaded file
# plus one extra byte to detect if the file is too large without having to fully
# load the file into this bytes object.
# Define prediction_lock to share access to prediction between requests
# within this Python process.

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
app = FastAPI(title="Trekmark")
logger = logging.getLogger(__name__)
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
prediction_lock = Lock()


# RESOLVE A CONFIGURED PATH
# Use the named environment variable to read a path, or fall back to the
# provided default if that variable is not set.
# Return absolute paths, interpreting relative paths under ROOT.
# This helper function creates a path but does not verify if that path
# exists.
# This function does not expand a leading tilde, nor does it resolve any
# environment variables within the path.

def configured_path(key, default):
    path = Path(os.getenv(key, default))
    return path if path.is_absolute() else ROOT / path


# CACHE THE RECOGNITION PIPELINE
# Store a successfully returned pipeline so that future calls can use
# that pre-loaded model and index rather than loading them each time
# a prediction is required.
# Each server worker will have its own cache; this is not a cross-worker
# lock.
# Error responses are not cached as successful returned pipelines.
# To update an already-cached pipeline due to changes to either the model or
# index configuration, either the server must be restarted or the cache must
# be explicitly cleared.

@lru_cache(maxsize=1)
def get_pipeline():
    # CHECK REQUIRED RECOGNITION FILES
    # Resolve LANDMARK_INDEX_PATH using the provided default (ROOT/artifacts/landmarks)
    # Ensure both references.json and images.faiss are files.
    # This function only ensures that the files exist; once the pipeline is loaded,
    # their content and compatibility with the defined model must still be verified.
    # If either of these files is missing, respond with HTTP 503.
    # This function does not serve to download any files or build a missing reference
    # index.

    directory = configured_path("LANDMARK_INDEX_PATH", "artifacts/landmarks")
    if not all((directory / name).is_file() for name in ("images.faiss", "references.json")):
        raise HTTPException(503, "Recognition data unavailable. The landmark reference index must be supplied before images can be identified.")
    # LOAD THE MODEL AND INDEX
    # Import LandmarkPipeline only when performing recognition is required.
    # The landmark_ml package must be able to be imported into Python.
    # Load both the model from LANDMARK_MODEL_PATH (with a default of ROOT/dinov2-small)
    # and the index from within the specified directory.
    # Return the loaded pipeline so it can be stored within the cache.

    from landmark_ml import LandmarkPipeline
    return LandmarkPipeline.load(directory, configured_path("LANDMARK_MODEL_PATH", "dinov2-small"))


# LOOK UP LANDMARK METADATA
# Return HTTP 503 if no DATABASE_URL has been configured.