# PERSISTENT ACCOUNTS, SAVED TRIPS, AND IMAGE STORAGE
# Provides persistent user accounts, saved trips, and image storage.
# This module will only create Trekmark-owned tables in the current database upon first
# use.
# Default image storage is Neon binary. For private S3-compatible image storage, set
# IMAGE_STORAGE=s3 along with S3_BUCKET, S3_ENDPOINT_URL (optional for AWS), AWS_ACCESS_KEY_ID,
# AWS_SECRET_ACCESS_KEY, and AWS_DEFAULT_REGION.
# Private S3 image keys will be hidden and all image URLs will be routed to the backend.


# IMPORTS
# Provides session tokens and password verification using secrets, HMAC, and hashing.
# Utilizes UUIDs to identify data and timestamps to identify creation date, expiry, and
# rate-limiting.
# Uses threading and OrderedDict to provide thread safe initialization and attempt tracking.
# Uses FastAPI to provide requests, responses, routing, and dependencies.
# Uses Pydantic to validate requests.
# Uses SQLAlchemy to query and create tables.
# Uses Pillow to convert, resize, rotate, and validate images uploaded to the service.
import hashlib

import hmac

import io

import json

import logging

import math

import os

import re

import secrets

import threading

import time

import uuid

from collections import OrderedDict



from fastapi import APIRouter, Depends, HTTPException, Request, Response

from pydantic import BaseModel, Field

from sqlalchemy import (MetaData, Table, Column, String, Text, Float, LargeBinary,

                        ForeignKey, UniqueConstraint, select, insert, update, delete)

from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from PIL import Image, ImageOps, UnidentifiedImageError



# ROUTER AND TABLE METADATA
# This module will be registered as a collection of endpoints in the main FastAPI
# application using APIRouter.
# There are four Trekmark-owned tables defined within a MetaData object.
# These will be created, but will not re-create training or landmark tables.
router = APIRouter()

metadata = MetaData()

# USER TABLE
# Create a record using a UUID user id, email, display_name, password hash, and
# creation_date.
# Use password hash to hash the password with a random salt rather than saving the
# password as plain text.
users = Table('trekmark_users', metadata,

    Column('id', String(36), primary_key=True), Column('email', String(254), nullable=False, unique=True),

    Column('display_name', String(80), nullable=False), Column('password_hash', Text, nullable=False),

    Column('created_at', Float, nullable=False))

# SESSION TABLE
# Create a record using token hash, expiry, and user_id.
# Set a foreign key linking to the user to cascade on deletion.
# Index on expiry and user_id.
# The token is not stored in the table but the hash of the token is. The token will be
# sent to the browser.
sessions = Table('trekmark_sessions', metadata,

    Column('token_hash', String(64), primary_key=True),

    Column('user_id', String(36), ForeignKey('trekmark_users.id', ondelete='CASCADE'), nullable=False, index=True),

    Column('expires_at', Float, nullable=False, index=True))

# SAVED-TRIP TABLE
# Create a record using title, JSON snapshot, destination_key, user_id, and timestamps.
# For each destination per user only one record can be created by that user for that
# destination. However, a user can create a record for the same destination independently.
# Set a foreign key linking to the user to cascade on deletion.
favorites = Table('trekmark_favorites', metadata,

    Column('id', String(36), primary_key=True),

    Column('user_id', String(36), ForeignKey('trekmark_users.id', ondelete='CASCADE'), nullable=False, index=True),

    Column('destination_key', String(64), nullable=False), Column('title', String(120), nullable=False),

    Column('snapshot', Text, nullable=False), Column('created_at', Float, nullable=False),

    Column('updated_at', Float, nullable=False), UniqueConstraint('user_id', 'destination_key'))

# IMAGE TABLE
# Create a record using storage, creation_date, and image_id.
# For database storage, save the image as a JPEG in the data field. For S3 storage, save
# the S3 object key.
# No user is linked in this table. Intended to store images from landmarks.
images = Table('trekmark_images', metadata,

    Column('id', String(36), primary_key=True), Column('data', LargeBinary),

    Column('object_key', String(200)), Column('storage', String(16), nullable=False),

    Column('created_at', Float, nullable=False))

# COOKIE AND SESSION LIFETIME
# The session cookie should be named trekmark_session.
# SESSION_SECONDS is thirty days. This has nothing to do with admin bearer tokens.
COOKIE = 'trekmark_session'

SESSION_SECONDS = 30 * 86400

# SHARED STORE AND LOCKS
# _store stores a Store object in the current Python process.
# _store_lock prevents multiple threads from attempting to initialize a Store
# object at the same time.
# _attempts and _attempt_lock allow synchronized access to per-process rate limiting.
_store = None

_store_lock = threading.Lock()

_attempts = OrderedDict()

_attempt_lock = threading.Lock()





# INITIALIZE STORAGE
# Store object stores the current database engine and calls metadata.create_all().
# This will create any tables that have been declared but have not yet been present in the
# database. This is not intended to be used to migrate existing tables by altering
# constraints or columns on existing tables.
class Store:

    def __init__(self, engine):

        self.engine = engine

        metadata.create_all(engine)





# GET THE SHARED STORE
# Using the database.py module, get_store() will lazily initialize a Store object using
# the database engine.
# Once the lock has been acquired, another check will determine whether the
# already-initialized Store object exists to allow for multiple threads to reuse an
# already initialized Store.
# If one of the ways handled results in failure during either importing the engine or
# creating the tables, this will log the failure and return a 503 HTTP error.
def get_store():

    global _store

    if _store is None:

        with _store_lock:

            if _store is None:

                try:

                    from database import engine

                    _store = Store(engine)

                except (ImportError, AttributeError, SQLAlchemyError):

                    logging.exception('Account tables could not be initialized')

                    raise HTTPException(503, 'Account storage is unavailable. Check the database connection and table creation permissions.')

    return _store





# ALLOWED FRONTEND ORIGINS
# Read FRONTEND_ORIGINS as a comma-delimited list and remove any excess spaces or
# trailing slashes.
# Default is localhost and 127.0.0.1 on port 5173.
def allowed_origins():

    return [origin.strip().rstrip('/') for origin in os.getenv(

        'FRONTEND_ORIGINS', 'http://localhost:5173,http://127.0.0.1:5173').split(',') if origin.strip()]





# PROTECT WRITE REQUESTS
# Require a custom header to force CORS preflight and validate the origin.
# Require X-Trekmark-Request: 1 and (if there is an Origin header) require that the
# origin be one of the allowed origins.
# If the custom header is present, there is no need for an Origin header.
# If the custom header is present, only cross-origin requests will trigger a preflight.
# Same-origin requests will not trigger a preflight. This must be handled by the main
# FastAPI application when configuring CORS.
# This is not a replacement for session authentication on protected routes.
def protect_write(request: Request):


    origin = request.headers.get('origin')

    if request.headers.get('x-trekmark-request') != '1' or (origin and origin.rstrip('/') not in allowed_origins()):

        raise HTTPException(403, 'This request must come from the Trekmark site.')





# RATE LIMITING
# Count attempts based on action and host within a five minute window.
# Default is 10 attempts within that window. Registering is limited to 5 attempts.
# Return a 429 HTTP error code when the maximum number of attempts has been reached.
# Only store 4096 items and remove the least recently used items.
# This is per-process and will be reset on restart.
def rate_limit(request, action, allowance=10):

    key = (request.client.host if request.client else 'unknown', action)

    now = time.monotonic()

    with _attempt_lock:

        entry = _attempts.get(key)

        count, expires = entry if entry and entry[1] > now else (0, now + 300)

        if count >= allowance:

            raise HTTPException(429, 'Too many attempts. Please wait five minutes.')

        _attempts[key] = (count + 1, expires)

        _attempts.move_to_end(key)

        while len(_attempts) > 4096:

            _attempts.popitem(last=False)





# HASH PASSWORDS
# Create a random 16 byte salt and store it as hexadecimal text.
# Use PBKDF2-HMAC-SHA256 with 600000 iterations to create the hash.
# Store the digest, iterations, salt, and algorithm as a single string.
def hash_password(password):

    salt = secrets.token_hex(16)

    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 600000).hex()

    return f'pbkdf2_sha256$600000${salt}${digest}'





# VERIFY PASSWORDS
# Extract the string to ensure that the correct algorithm and iterations are present.
# Create a hash of the stored salt and password.
# Utilize hmac.compare_digest() to compare digests. Return False if any malformed values
# are encountered and handled.
def verify_password(password, stored):

    try:

        algorithm, iterations, salt, digest = stored.split('$')

        if algorithm != 'pbkdf2_sha256' or int(iterations) != 600000:

            return False

        expected = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), int(iterations)).hex()

        return hmac.compare_digest(digest, expected)

    except (ValueError, TypeError):

        return False





# PUBLIC USER RESPONSE
# Only return display_name, email, and id. Do not return sessions or password hashes.
def public_user(row):

    return {'id': row['id'], 'email': row['email'], 'display_name': row['display_name']}





# CREATE A SESSION
# Create a random URL-safe token. Remove any expired sessions. Create a new session with
# a SHA256 hash of the new token, thirty day expiry, and user_id. Save this session within a
# transaction.
# Set the token as an HttpOnly cookie with SameSite=Lax and path=/ .
# If the request is made over HTTPS or SESSION_COOKIE_SECURE=true, enable the Secure
# cookie flag.
# Set no-store on the response to ensure responses about account/session data are not
# cached.
def new_session(user_id, request, response, store):

    token = secrets.token_urlsafe(32)

    now = time.time()

    with store.engine.begin() as connection:

        connection.execute(delete(sessions).where(sessions.c.expires_at <= now))

        connection.execute(insert(sessions).values(token_hash=hashlib.sha256(token.encode()).hexdigest(), user_id=user_id, expires_at=now + SESSION_SECONDS))

    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True,

        secure=request.url.scheme == 'https' or os.getenv('SESSION_COOKIE_SECURE', '').lower() == 'true',

        samesite='lax', path='/')

    response.headers['Cache-Control'] = 'no-store'





# RESOLVE THE CURRENT USER
# Retrieve the session cookie and return a 401 if the cookie does not exist.
# Hash the token and link the user and session tables to find a match for the unexpired
# session.
# Return a 401 if no match is found. If a match is found, return the public user data.
# This is used to resolve the user data needed to scope saved trips.
def current_user(request: Request):

    token = request.cookies.get(COOKIE)

    if not token:

        raise HTTPException(401, 'Sign in to view and save your trips.')

    store = get_store()

    with store.engine.connect() as connection:

        row = connection.execute(select(users).join(sessions, users.c.id == sessions.c.user_id).where(

            sessions.c.token_hash == hashlib.sha256(token.encode()).hexdigest(), sessions.c.expires_at > time.time())).mappings().first()

    if not row:

        raise HTTPException(401, 'Your session expired. Please sign in again.')

    return public_user(row)





# CREDENTIAL REQUEST MODELS
# Credentials model validates email and password string length.
# During registration, the display_name must be between 1 and 80 characters.
# During registration, the password must also be at least 10 characters.
class Credentials(BaseModel):

    email: str = Field(min_length=3, max_length=254)

    password: str = Field(min_length=1, max_length=128)





class Registration(Credentials):

    display_name: str = Field(min_length=1, max_length=80)





# NORMALIZE EMAIL
# Remove the email and apply casefold() before storing and looking up data.
# The intended regular expression only ensures that the email is in the correct format
# to be an email.
# This regular expression ensures there is text around the @ symbol and a dot in the
# domain.
# This does not confirm that an email address belongs to the user.
def normalized_email(value):

    value = value.strip().casefold()

    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', value):

        raise HTTPException(422, 'Enter a valid email address.')

    return value





# REGISTER A TRAVELER
# Protect and rate-limit the request, normalize the email, and remove any whitespace from
# the display name.
# Reject a short password or blank display name with HTTP 422.
# Generate a UUID and a password hash and insert the traveler into the database within a
# transaction.
# Return a 409 if an handled integrity constraint (like duplicate email addresses) is
# violated.
# After creating the account, create a session and return the public account information.
@router.post('/api/auth/register', dependencies=[Depends(protect_write)])

def register(body: Registration, request: Request, response: Response):

    rate_limit(request, 'register', 5)

    email = normalized_email(body.email)

    name = body.display_name.strip()

    if not name or len(body.password) < 10:

        raise HTTPException(422, 'Enter your name and use a password with at least 10 characters.')

    store = get_store()

    row = {'id': str(uuid.uuid4()), 'email': email, 'display_name': name,

           'password_hash': hash_password(body.password), 'created_at': time.time()}

    try:

        with store.engine.begin() as connection:

            connection.execute(insert(users).values(**row))

    except IntegrityError:

        raise HTTPException(409, 'An account already uses that email. Sign in instead.')

    new_session(row['id'], request, response, store)

    return {'user': public_user(row)}





# TRAVELER LOGIN
# Protect and rate-limit the request, normalize the email, and retrieve the user.
# Perform the same password validation as for a non-existing user.
# If no user exists, use a dummy PBKDF2 password hash format so that even if there is no
# user, they must still perform password derivation. This does not mean that performing
# this will take the same amount of time for either a matching user or a non-existing user.
# Return a generic 401 error if the user does not exist or the password is incorrect.
# If successful, create a session and return the public account information.
@router.post('/api/auth/login', dependencies=[Depends(protect_write)])

def login(body: Credentials, request: Request, response: Response):

    rate_limit(request, 'login')

    store = get_store()

    email = normalized_email(body.email)

    with store.engine.connect() as connection:

        row = connection.execute(select(users).where(users.c.email == email)).mappings().first()


    stored = row['password_hash'] if row else 'pbkdf2_sha256$600000$' + '00' * 16 + '$' + '00' * 32

    if not verify_password(body.password, stored) or not row:

        raise HTTPException(401, 'The email or password is incorrect.')

    new_session(row['id'], request, response, store)

    return {'user': public_user(row)}





# CURRENT ACCOUNT ENDPOINT
# GET /api/auth/me requires current_user and returns the current user.
# Set Cache-Control: no-store on the returned response.
@router.get('/api/auth/me')

def me(response: Response, user=Depends(current_user)):

    response.headers['Cache-Control'] = 'no-store'

    return {'user': user}





# TRAVELER LOGOUT
# Protect the request. If a token exists within the request, delete the session that
# matches the hash of the token. Remove the token cookie and return a status of ok.
# This does not delete saved trips or accounts.
@router.post('/api/auth/logout', dependencies=[Depends(protect_write)])

def logout(request: Request, response: Response):

    token = request.cookies.get(COOKIE)

    if token:

        with get_store().engine.begin() as connection:

            connection.execute(delete(sessions).where(sessions.c.token_hash == hashlib.sha256(token.encode()).hexdigest()))

    response.delete_cookie(COOKIE, path='/')

    response.headers['Cache-Control'] = 'no-store'

    return {'status': 'ok'}





# SAVED-TRIP REQUEST MODEL
# FavoriteBody requires a title between 1 and 120 characters and a destination.
# When saving a favorite, the title must not be empty after whitespace is removed.
class FavoriteBody(BaseModel):

    destination: dict

    title: str = Field(min_length=1, max_length=120)





# VALIDATE A DESTINATION SNAPSHOT
# Require that the destination name not be empty.
# Require lng and lat to be able to be converted to finite numbers (within plus or minus 180 and
# 90 respectively). These validations do not change the lat/lng values stored in the
# destination object.
# The destination must be serializable as JSON with all non-ASCII characters left intact,
# with no NaN values. Rejects invalid payloads or JSON values greater than 250000 bytes.
def clean_snapshot(destination):

    if not isinstance(destination.get('name'), str) or not destination['name'].strip():

        raise HTTPException(422, 'Choose a destination before saving your trip.')

    for key, bound in [('lat', 90), ('lng', 180)]:

        try:

            value = destination[key]

            if value is None or value == '' or not math.isfinite(float(value)) or abs(float(value)) > bound:

                raise ValueError()

        except (KeyError, ValueError, TypeError):

            raise HTTPException(422, 'This trip needs valid destination coordinates.')

    try:

        payload = json.dumps(destination, allow_nan=False, ensure_ascii=False)

    except (ValueError, TypeError):

        raise HTTPException(422, 'The trip could not be saved. Select the destination again.')

    if len(payload.encode()) > 250000:

        raise HTTPException(413, 'This trip is too large to save.')

    # DESTINATION IDENTITY
    # Try landmarkId first, then id, and finally a tuple of name, latitude, and longitude.
    # Convert this to text and create a SHA256 hash of that to determine the destination key.
    # Return the destination key and the serialized destination snapshot. The destination key
    # is not for every change made to a saved trip, but rather to identify the destination.
    identity = str(destination.get('landmarkId') or destination.get('id') or (destination['name'], destination['lat'], destination['lng']))

    return payload, hashlib.sha256(identity.encode()).hexdigest()





# LIST PRIVATE SAVED TRIPS
# GET /api/favorites requires current_user and only returns data for that user.
# Sort by updated_at in descending order and decode the JSON snapshot.
# Return the ID, title, destination, and timestamps with no-store on the response.
@router.get('/api/favorites')

def list_favorites(response: Response, user=Depends(current_user)):

    response.headers['Cache-Control'] = 'no-store'

    with get_store().engine.connect() as connection:

        rows = connection.execute(select(favorites).where(favorites.c.user_id == user['id']).order_by(favorites.c.updated_at.desc())).mappings().all()

    return {'favorites': [{'id': row['id'], 'title': row['title'], 'destination': json.loads(row['snapshot']),

            'created_at': row['created_at'], 'updated_at': row['updated_at']} for row in rows]}





# SAVE OR UPDATE A PRIVATE TRIP
# POST /api/favorites requires current_user and write protection.
# Validate the destination snapshot and create a destination key using the snapshot.
# Reject a blank title after removing whitespace.
# Due to the unique combination of user and destination, saving again can update the same
# record.
# Within a transaction, retrieve a record with the same user and destination. If the
# record exists, update the snapshot, title, and updated_at while keeping the existing ID.
# If no record exists, create a new record with a UUID, creation_date, and updated_at.
# Return a 409 if a conflict is found and an integrity constraint violation is caught as
# attempting to insert a duplicate.
# Return the ID of the created or updated record after successfully completing a
# transaction.
@router.post('/api/favorites', dependencies=[Depends(protect_write)])

def save_favorite(body: FavoriteBody, user=Depends(current_user)):

    payload, identity = clean_snapshot(body.destination)

    title = body.title.strip()

    if not title:

        raise HTTPException(422, 'Give your saved trip a name.')

    store = get_store()

    now = time.time()


    try:

        with store.engine.begin() as connection:

            existing = connection.execute(select(favorites.c.id).where(favorites.c.user_id == user['id'], favorites.c.destination_key == identity)).scalar()

            if existing:

                connection.execute(update(favorites).where(favorites.c.id == existing).values(title=title, snapshot=payload, updated_at=now))

                favorite_id = existing

            else:

                favorite_id = str(uuid.uuid4())

                connection.execute(insert(favorites).values(id=favorite_id, user_id=user['id'], destination_key=identity,

                    title=title, snapshot=payload, created_at=now, updated_at=now))

    except IntegrityError:

        raise HTTPException(409, 'This trip was saved by another request. Open Saved trips to view it.')

    return {'status': 'saved', 'id': favorite_id}





# DELETE A PRIVATE SAVED TRIP
# DELETE /api/favorites/{favorite_id} requires current_user and write protection.
# Only delete if the record matches the provided favorite_id and its user_id matches the
# current user.
# Return a 404 if no matching record owned by the current user was deleted.
# This deletes a saved trip, not an image or landmark.
@router.delete('/api/favorites/{favorite_id}', dependencies=[Depends(protect_write)])

def remove_favorite(favorite_id: str, user=Depends(current_user)):

    with get_store().engine.begin() as connection:

        result = connection.execute(delete(favorites).where(favorites.c.id == favorite_id, favorites.c.user_id == user['id']))

        if not result.rowcount:

            raise HTTPException(404, 'Saved trip not found.')

    return {'status': 'deleted'}





# PREPARE AN UPLOADED IMAGE
# Validate that the image is bytes, remove any metadata, and convert to JPEG.
# Reject images that are blank or larger than ten MiB with HTTP 413.
# Using Pillow, decode the image and only accept JPEG, PNG or WebP images with at most
# 25000000 pixels. Read the pixels and rotate if needed based on the EXIF orientation. Convert
# the pixels to RGB.
# Create a thumbnail that fits within 2400 by 2400 pixels without resizing.
# Save a new JPEG image at quality 88 without passing through any metadata.
# Return HTTP 422 if there is a handled failure during decoding, format, or decompression.
def prepare_image(content):



    if not content or len(content) > 10 * 1024 * 1024:

        raise HTTPException(413, 'Choose a JPG, PNG or WebP image smaller than 10 MB.')

    try:

        with Image.open(io.BytesIO(content)) as source:

            if source.format not in ('JPEG', 'PNG', 'WEBP') or source.width * source.height > 25000000:

                raise ValueError()

            source.load()

            image = ImageOps.exif_transpose(source).convert('RGB')

            image.thumbnail((2400, 2400))

            output = io.BytesIO()

            image.save(output, format='JPEG', quality=88, optimize=True)

            return output.getvalue()

    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):

        raise HTTPException(422, 'That file is not a supported image. Choose a JPG, PNG or WebP image.')





# S3 CLIENT
# Import boto3 and use an optionally specified custom endpoint to create an S3 client.
# Use AWS_DEFAULT_REGION or auto, Signature Version 4, connection and read timeouts, and
# the limited retry policy configured. Boto3 will handle authentication separately.
# Return a 503 with a message about the dependency if the required import fails.
def s3_client():

    try:

        import boto3

        from botocore.config import Config

        return boto3.client('s3', endpoint_url=os.getenv('S3_ENDPOINT_URL') or None,

            region_name=os.getenv('AWS_DEFAULT_REGION', 'auto'),

            config=Config(signature_version='s3v4', connect_timeout=8, read_timeout=15, retries={'max_attempts': 1}))

    except ImportError:

        raise HTTPException(503, 'Install the updated backend requirements before using object storage.')





# STORE AN IMAGE
# Before storing the uploaded image, normalize it, and assign it a UUID.
# Read the IMAGE_STORAGE setting. If this is database, store the image as JPEG in the
# database. If this is s3, store a landmarks/{image_id}.jpg in S3.
# Before uploading an image, S3_BUCKET must be set as images with content type
# image/jpeg.
# Log an error when an upload fails and return a 503 for any handled storage failures.
def store_image(content):

    data = prepare_image(content)

    image_id = str(uuid.uuid4())

    mode = os.getenv('IMAGE_STORAGE', 'database').lower()

    key = f'landmarks/{image_id}.jpg'

    if mode not in ('database', 's3'):

        raise HTTPException(503, 'IMAGE_STORAGE must be database or s3.')

    if mode == 's3':

        bucket = os.getenv('S3_BUCKET')

        if not bucket:

            raise HTTPException(503, 'Configure S3_BUCKET before using object storage.')

        try:

            s3_client().put_object(Bucket=bucket, Key=key, Body=data, ContentType='image/jpeg')

        except HTTPException:

            raise

        except Exception:

            logging.exception('Image object upload failed')

            raise HTTPException(503, 'Image storage is unavailable. Please try again later.')

    try:

        with get_store().engine.begin() as connection:

            # RECORD IMAGE STORAGE
            # Add a trekmark_images record with either a JPEG stored in the database or an object
            # key stored in S3. Also track the mode and creation time for both.
            # If uploading an S3 image fails to create its database record, attempt to remove the
            # uploaded object to ensure there is not an uncommitted image remaining. Log a failure
            # during this cleanup step and then re-throw the creation error.
            # Return the image ID. Users can use this to create a URL pointing to the backend image.
            connection.execute(insert(images).values(id=image_id, data=data if mode == 'database' else None,

                object_key=key if mode == 's3' else None, storage=mode, created_at=time.time()))

    except Exception:

        if mode == 's3':

            try:

                s3_client().delete_object(Bucket=os.environ['S3_BUCKET'], Key=key)

            except Exception:

                logging.exception('Could not remove uncommitted image object')

        raise

    return image_id





# DISCARD AN IMAGE
# Within a transaction, query for the image.
# If the image was stored in S3, delete the object in S3 before deleting it from the
# database.
# Either way, delete the database record. Deleting from S3 and deleting from the database
# are two separate steps and this function does not provide an atomic transaction between
# both.
def discard_image(image_id):

    with get_store().engine.begin() as connection:

        row = connection.execute(select(images).where(images.c.id == image_id)).mappings().first()

        if row and row['storage'] == 's3':

            s3_client().delete_object(Bucket=os.environ['S3_BUCKET'], Key=row['object_key'])

        connection.execute(delete(images).where(images.c.id == image_id))





# SERVE A LANDMARK IMAGE
# GET /media/{image_id}.jpg retrieves the image and returns 404 if the image is not found.
# Retrieve the JPEG from the database or get the object from the configured S3 bucket and
# close the response after reading. Return a 503 if there is a handled failure when reading
# from S3.
# Set content-type to image/jpeg and set cache to be public for one day. Set nosniff.
# This endpoint does not require current_user. Regardless of whether the associated S3
# bucket is public or private, backend images can be accessed through image ID for
# any user.
# This serves landmark images. Private saved trips are scoped to users via other
# authenticated endpoints.
@router.get('/media/{image_id}.jpg', name='landmark_media')

def media(image_id: str):

    with get_store().engine.connect() as connection:

        row = connection.execute(select(images).where(images.c.id == image_id)).mappings().first()

    if not row:

        raise HTTPException(404, 'Image not found.')

    data = row['data']

    if row['storage'] == 's3':

        try:

            body = s3_client().get_object(Bucket=os.environ['S3_BUCKET'], Key=row['object_key'])['Body']

            try:

                data = body.read()

            finally:

                body.close()

        except Exception:

            raise HTTPException(503, 'This image is temporarily unavailable.')

    return Response(content=data, media_type='image/jpeg', headers={

        'Cache-Control': 'public, max-age=86400', 'X-Content-Type-Options': 'nosniff'})