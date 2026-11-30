# DATABASE ACCESS AND COMMUNITY SUBMISSION MANAGEMENT
# This module manages access to a shared SQLAlchemy database for reviewing community
# submissions, accessing landmark photos, accessing landmark metadata, and finding
# nearby landmarks.
# This module queries existing tables without defining or creating them.
# Queries assume that the tables user_submissions, migrated_submissions, and
# training_data exist with the specified columns and compatible constraints.
# This module does not manage traveler accounts or saved itineraries.

# IMPORTS
# os accesses the DATABASE_URL environment variable (privately).
# load_dotenv uses python-dotenv's default behavior to load local settings from
# a discovered .env file.
# create_engine creates a shared SQLAlchemy engine and connection pool.
# text allows SQL strings to be bound separately from the SQL itself.

import os

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

# LOAD DATABASE SETTINGS
# Load the settings (using dotenv) before accessing DATABASE_URL.
# By default, existing environment variables are not overridden.
# Because no .env file path is provided here, the discovery behavior relies on
# dotenv's context.
# Access the database connection string from the environment rather than hardcoding
# it here. If DATABASE_URL is missing or empty when this module is imported,
# a RuntimeError is raised. This error references .env, but providing DATABASE_URL
# via the shell is also accepted.

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is not set in the .env file.")

# CREATE THE SHARED ENGINE
# Create a single engine that can be reused by functions in this module.
# Typically, creating an engine will not establish an actual database connection
# until it is actually required.
# pool_pre_ping ensures that when a connection is pulled from the pool,
# stale connections are replaced before use.
# This does not guarantee that a query or connection will not fail later.
# DATABASE_URL determines the database driver and connection settings.

engine = create_engine(DATABASE_URL, pool_pre_ping=True)


# CONNECTION AND TRANSACTION CONTEXTS
# engine.connect() returns a connection that can be used to run queries.
# When the context exits, the connection is returned to the pool,
# and any results are collected before exiting the context.
# engine.begin() returns a connection to begin a write transaction.
# If the transaction is successful, it will be committed; otherwise, it will be
# rolled back due to an exception.
# In this module, database exceptions can be propagated to the calling code.
# Handling requests, authentication, and validation must be managed elsewhere.

# CHECK THE DATABASE CONNECTION
# Run SELECT 1 to verify that a connection can execute a simple SQL query.
# Only return True after successfully completing the query.
# If the query fails, an exception is raised rather than returning False.
# This function does not validate landmark or table information for the app.

def check_database_connection():
    """Checks that the backend can successfully connect to Neon."""
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))

    return True


# GET ONE LANDMARK RECORD
# Query training_data for rows with the specified landmark_id.
# A landmark may have multiple such rows (e.g., representing different reference
# photos).
# Sort by ascending id with NULLs last and return at most one result.
# This should return a consistent row if the sorting keys uniquely identify the
# rows and the stored data has not changed.
# Return the record’s id, image_url, landmark_id, category, name, coordinates,
# city, state, and country.
# Use named parameters (rather than string-interpolation) to bind landmark_id.
# If no record is found, return None. Otherwise, convert the result mapping to a
# regular dictionary.

def get_landmark(landmark_id: int):
    """Returns the same first row for a landmark while its database rows are unchanged."""
    with engine.connect() as connection:
        result = connection.execute(
            text(
                """
                SELECT
                    id,
                    url,
                    landmark_id,
                    category_name,
                    name,
                    lat,
                    lon,
                    city,
                    state,
                    country
                FROM training_data
                WHERE landmark_id = :landmark_id
                -- A landmark has multiple photo rows. Choose by a stable ID
                -- so separate uploads do not select an arbitrary database row.
                ORDER BY id ASC NULLS LAST
                LIMIT 1
                """
            ),
            {"landmark_id": landmark_id},
        ).mappings().first()

    return dict(result) if result else None


# GET LANDMARK PHOTOS
# Return at most the specified number of distinct, non-blank, non-NULL URL strings
# for the specified landmark.
# Using TRIM(url) to determine if a URL is blank means that returned URLs are not
# normalized (trimmed or otherwise).
# Sort URL strings alphabetically before limiting to ensure consistent results.
# By default, return at most 5 URLs, but callers can specify a different number.
# DISTINCT prevents duplicate *stored* strings from being returned, not duplicate
# URLs representing the same photo.
# Return at most an empty list if no matching rows are found; otherwise,
# return a list containing only truthy URLs.
# This helper function does not download any images or validate that any URLs
# are accessible.

def get_landmark_photos(landmark_id: int, limit: int = 5):
    """Returns unique Neon image URLs in a consistent order for this landmark."""
    with engine.connect() as connection:
        results = connection.execute(
            text(
                """
                SELECT DISTINCT url
                FROM training_data
                WHERE landmark_id = :landmark_id
                  AND url IS NOT NULL
                  AND TRIM(url) <> ''
                -- DISTINCT URLs also need an order before applying the limit.
                ORDER BY url ASC
                LIMIT :limit
                """
            ),
            {
                "landmark_id": landmark_id,
                "limit": limit,
            },
        ).mappings().all()

    return [row["url"] for row in results if row.get("url")]


# FIND NEARBY DISTINCT LANDMARKS
# Accept a starting latitude and longitude, the ID of the current landmark to
# exclude, a maximum number of results to return, and the maximum distance
# (in kilometers) to search within.
# By default, return 3 results within 600 kilometers.
# This function does not validate limits or coordinates in Python explicitly.

def get_nearby_landmarks(
    lat: float,
    lon: float,
    landmark_id: int,
    limit: int = 3,
    max_distance_km: float = 600.0,
):
    """Returns nearby distinct landmarks using latitude and longitude."""
    # GROUP REFERENCE ROWS BY LANDMARK
    # Using a common table expression called landmark_groups, one grouped row is
    # created per landmark ID.
    # Rows are excluded based on having no id or coordinates, and by excluding the
    # current landmark.
    # The average of the latitudes and longitudes from reference rows is used as the
    # representative coordinates for each potential landmark.
    # For the group’s selected values (each returned in a separate select), the maximum
    # value is returned for name, category, city, state, country, and photo URL.
    # These fields may come from different reference rows; they are not necessarily
    # derived from a single original database row.
    # MAX(url) does not ensure that the selected image actually exists or is
    # accessible.

    # COMPUTE GREAT-CIRCLE DISTANCE
    # Using a common table expression called distances, the spherical law of cosines
    # is used to calculate the distance between the provided coordinates and each
    # potential landmark’s averaged coordinates.
    # Angle calculations use radians, which are calculated by converting degrees.
    # The angle is multiplied by 6371 which is an approximation of the Earth’s radius
    # (in kilometers).
    # Using GREATEST and LEAST to clamp the cosine result between -1 and 1
    # before using acos() prevents errors due to floating-point rounding being very
    # close to these bounds.
    # This function returns a distance approximation on the Earth’s surface (not a
    # walking or driving distance).

    query = text(
        """
        WITH landmark_groups AS (
            SELECT
                landmark_id,
                MAX(name) AS name,
                MAX(category_name) AS category_name,
                MAX(city) AS city,
                MAX(state) AS state,
                MAX(country) AS country,
                AVG(lat) AS lat,
                AVG(lon) AS lon,
                MAX(url) AS url
            FROM training_data
            WHERE landmark_id IS NOT NULL
              AND lat IS NOT NULL
              AND lon IS NOT NULL
              AND landmark_id <> :landmark_id
            GROUP BY landmark_id
        ),
        distances AS (
            SELECT
                landmark_id,
                name,
                category_name,
                city,
                state,
                country,
                lat,
                lon,
                url,
                (
                    6371 * acos(
                        LEAST(
                            1,
                            GREATEST(
                                -1,
                                cos(radians(:lat))
                                * cos(radians(lat))
                                * cos(radians(lon) - radians(:lon))
                                + sin(radians(:lat))
                                * sin(radians(lat))
                            )
                        )
                    )
                ) AS distance_km
            FROM landmark_groups
        )
        SELECT
            landmark_id,
            name,
            category_name,
            city,
            state,
            country,
            lat,
            lon,
            url,
            distance_km
        FROM distances
        WHERE distance_km <= :max_distance_km
        ORDER BY distance_km ASC
        LIMIT :limit
        """
    )

    # FILTER AND RETURN NEARBY RESULTS
    # Only include results with distance_km ≤ max_distance_km
    # Sort by nearest first and apply the requested limit
    # If multiple results have the same distance, there is no additional sorting
    # order to apply
    # All ids, distances, limits, and coordinates are bound as query parameters
    # Return a list of dictionaries containing metadata, coordinates, URL, and distance
    # This function may return fewer than requested if there are too few results

    with engine.connect() as connection:
        results = connection.execute(
            query,
            {
                "lat": lat,
                "lon": lon,
                "landmark_id": landmark_id,
                "max_distance_km": max_distance_km,
                "limit": limit,
            },
        ).mappings().all()

    return [dict(row) for row in results]


# CREATE A PENDING COMMUNITY SUBMISSION
# Insert the provided image_url, name, coordinates, and location fields into
# user_submissions with an explicitly set status of pending.
# If not provided, city, state, latitude, and longitude will be set to None.
# Using a transaction ensures that the insert is only committed if the block
# succeeds.
# RETURNING submission_id retrieves the id of the inserted row.
# scalar_one() requires exactly one return scalar.
# After the transaction successfully executes, return that id to the caller.
# This helper only stores the URL as a string; it does not upload the image
# data or create the actual image object referenced by that URL. Furthermore,
# this function does not validate URLs or coordinates.

def create_user_submission(
    image_url: str,
    name: str,
    country: str,
    city=None,
    state=None,
    lat=None,
    lon=None,
):
    """Creates a new pending user submission."""
    with engine.begin() as connection:
        result = connection.execute(
            text(
                """
                INSERT INTO user_submissions (
                    url,
                    name,
                    lat,
                    lon,
                    city,
                    state,
                    country,
                    status
                )
                VALUES (
                    :url,
                    :name,
                    :lat,
                    :lon,
                    :city,
                    :state,
                    :country,
                    'pending'
                )
                RETURNING submission_id
                """
            ),
            {
                "url": image_url,
                "name": name,
                "lat": lat,
                "lon": lon,
                "city": city,
                "state": state,
                "country": country,
            },
        ).scalar_one()

    return result


# LIST PENDING SUBMISSIONS
# Query all rows with a status of pending or NULL (treated as pending)
# Sort by ascending submission_id and return each row as a dictionary
# This helper does not limit or paginate the results

def get_pending_submissions():
    """Returns all user submissions that are still waiting for review."""
    with engine.connect() as connection:
        results = connection.execute(
            text(
                """
                SELECT *
                FROM user_submissions
                WHERE status = 'pending'
                   OR status IS NULL
                ORDER BY submission_id ASC
                """
            )
        ).mappings().all()

    return [dict(row) for row in results]


# LIST REVIEWED SUBMISSIONS BEFORE MIGRATION
# Query rows in user_submissions that are either approved or rejected
# and still exist in the table (before clean_tables is run).
# Exclude pending rows and only select rows with one of the two specified statuses
# Sort by ascending submission_id and return as a list of dictionaries
# This function does not read migrated_submissions or restore any migrations

def get_non_migrated_submissions():
    """
    Returns reviewed submissions that have not been migrated yet.

    This includes approved and rejected submissions so the admin can
    correct an accidental decision before the migration step.
    """
    with engine.connect() as connection:
        results = connection.execute(
            text(
                """
                SELECT *
                FROM user_submissions
                WHERE status IN ('approved', 'rejected')
                ORDER BY submission_id ASC
                """
            )
        ).mappings().all()

    return [dict(row) for row in results]


# SEARCH EXISTING LANDMARKS
# Remove whitespace from the provided search text and surround it with percent
# signs to create a case-insensitive search for substring matches.
# Both name and category_name are searched using PostgreSQL’s ILIKE
# The search pattern is bound as a parameter to ensure that it is separate from
# the SQL.
# Within the user-provided text, any percent or underscore characters will keep
# their intended wildcard meaning; parameter binding does not escape these
# characters within the search pattern.
# An empty search will be represented as %% which will match any non-NULL
# category or name.
# Return at most 100 distinct combinations of id, category, name, city, state,
# and country.
# This is not guaranteed to return a single row per id if the values differ
# This list is sorted by name in ascending order with NULL names last

def train_search(search_text: str):
    """
    Searches training_data by landmark name or category name.

    This lets the admin check whether a landmark already exists and
    see which category_name values are currently being used.
    """
    pattern = f"%{search_text.strip()}%"

    with engine.connect() as connection:
        results = connection.execute(
            text(
                """
                SELECT DISTINCT
                    landmark_id,
                    category_name,
                    name,
                    city,
                    state,
                    country
                FROM training_data
                WHERE name ILIKE :pattern
                   OR category_name ILIKE :pattern
                ORDER BY name ASC NULLS LAST
                LIMIT 100
                """
            ),
            {"pattern": pattern},
        ).mappings().all()

    return [dict(row) for row in results]


# APPROVE A SUBMISSION WITH OPTIONAL CORRECTIONS
# Prepare a static set of fields (with None as defaults) that can be edited.
# Keep the provided submission_id separate so that it cannot be overwritten by
# provided data
# If info contains model_dump(), use that object as a dictionary
# Otherwise, use a provided dictionary directly; any unsupported input types
# will not provide any correction values
# Only copy the recognized fields from the provided data; any additional keys
# are ignored
# Update the selected row by setting its status to approved in a single
# transaction

def approve_submission(submission_id: int, info=None):
    """
    Marks a submission as approved.

    If the frontend sends corrected information, that information is saved
    at the same time before the status changes.
    """
    values = {
        "submission_id": submission_id,
        "url": None,
        "landmark_id": None,
        "category_name": None,
        "name": None,
        "lat": None,
        "lon": None,
        "city": None,
        "state": None,
        "country": None,
    }

    if info:
        if hasattr(info, "model_dump"):
            incoming = info.model_dump()
        elif isinstance(info, dict):
            incoming = info
        else:
            incoming = {}

        for key in values:
            if key != "submission_id" and key in incoming:
                values[key] = incoming[key]

    # PRESERVE EXISTING VALUES WHEN APPROVING
    # COALESCE uses the provided non-NULL value or uses the existing column value
    # Thus, both omitting a value and explicitly providing None will preserve
    # existing values
    # Strings that are empty and values of 0 are not NULL and can be used to replace
    # existing values
    # These options cannot be used to set a column to NULL in SQL
    # The UPDATE does not impose any restrictions on a row’s current status
    # Return True if at least one row was matched; otherwise, return False
    # Simply approving a row does not copy it to training_data or recreate a FAISS
    # index

    with engine.begin() as connection:
        result = connection.execute(
            text(
                """
                UPDATE user_submissions
                SET
                    url = COALESCE(:url, url),
                    landmark_id = COALESCE(:landmark_id, landmark_id),
                    category_name = COALESCE(:category_name, category_name),
                    name = COALESCE(:name, name),
                    lat = COALESCE(:lat, lat),
                    lon = COALESCE(:lon, lon),
                    city = COALESCE(:city, city),
                    state = COALESCE(:state, state),
                    country = COALESCE(:country, country),
                    status = 'approved'
                WHERE submission_id = :submission_id
                """
            ),
            values,
        )

    return result.rowcount > 0


# REJECT A SUBMISSION
# Update the selected row by setting its status to rejected without removing its
# data
# Use a transaction to perform the UPDATE, providing submission_id as a bound
# parameter
# This query does not impose any restrictions on the selected row’s current
# status
# Return True if a row was matched; otherwise, return False if no such row
# existed
# Once rejected, rows can still be reviewed until they are either migrated or
# explicitly deleted

def reject_submission(submission_id: int):
    """Marks a submission as rejected without deleting it."""
    with engine.begin() as connection:
        result = connection.execute(
            text(
                """
                UPDATE user_submissions
                SET status = 'rejected'
                WHERE submission_id = :submission_id
                """
            ),
            {"submission_id": submission_id},
        )

    return result.rowcount > 0


# UPDATE EDITABLE SUBMISSION FIELDS
# Accept either a dictionary or a model-like object using model_dump().
# If the input is not supported, treat it as an empty dictionary.
# Create a parameter dictionary containing only supported fields (including status)
# Update the row identified by a separately provided submission_id
# Use COALESCE to preserve existing values if a value is not provided or is None
# Like with approval, this cannot be used to set a stored value to NULL in SQL
# This function does not validate the provided values (or any other editable
# fields); such validations, if required, must be enforced by the database
# constraints or the caller
# Return True if at least one row was matched in the UPDATE

def update_submission(submission_id: int, info):
    """Updates editable fields on a user submission."""
    if hasattr(info, "model_dump"):
        incoming = info.model_dump()
    elif isinstance(info, dict):
        incoming = info
    else:
        incoming = {}

    values = {
        "submission_id": submission_id,
        "url": incoming.get("url"),
        "landmark_id": incoming.get("landmark_id"),
        "category_name": incoming.get("category_name"),
        "name": incoming.get("name"),
        "lat": incoming.get("lat"),
        "lon": incoming.get("lon"),
        "city": incoming.get("city"),
        "state": incoming.get("state"),
        "country": incoming.get("country"),
        "status": incoming.get("status"),
    }

    with engine.begin() as connection:
        result = connection.execute(
            text(
                """
                UPDATE user_submissions
                SET
                    url = COALESCE(:url, url),
                    landmark_id = COALESCE(:landmark_id, landmark_id),
                    category_name = COALESCE(:category_name, category_name),
                    name = COALESCE(:name, name),
                    lat = COALESCE(:lat, lat),
                    lon = COALESCE(:lon, lon),
                    city = COALESCE(:city, city),
                    state = COALESCE(:state, state),
                    country = COALESCE(:country, country),
                    status = COALESCE(:status, status)
                WHERE submission_id = :submission_id
                """
            ),
            values,
        )

    return result.rowcount > 0


# DELETE A COMMUNITY SUBMISSION
# Remove the user_submissions row matching the provided submission_id
# Return True if a row was matched; commit if successful
# This function does not explicitly remove rows from training_data or
# migrated_submissions or remove the associated image objects
# Any further effects may depend on the schema, based on foreign keys or triggers

def delete_submission(submission_id: int):
    """Deletes a user submission completely."""
    with engine.begin() as connection:
        result = connection.execute(
            text(
                """
                DELETE FROM user_submissions
                WHERE submission_id = :submission_id
                """
            ),
            {"submission_id": submission_id},
        )

    return result.rowcount > 0


# MIGRATE REVIEWED SUBMISSIONS
# In one transaction via engine.begin(), handle approved and rejected
# submissions.
# Load all approved and all rejected rows into memory before performing any
# operations.
# Migrated submissions are not included in this migration loop.
# Separate counters for approved and rejected rows are initialized.
# If an unhandled SQL operation fails, the transaction will roll back
# writing changes.
# This function does not train a model or update the local FAISS reference index

def clean_tables():
    """
    Moves reviewed submissions out of user_submissions.

    Approved rows are copied to training_data and migrated_submissions.
    Rejected rows are copied to migrated_submissions only.

    After the copy succeeds, the reviewed rows are removed from
    user_submissions.
    """
    with engine.begin() as connection:
        approved_rows = connection.execute(
            text(
                """
                SELECT *
                FROM user_submissions
                WHERE status = 'approved'
                """
            )
        ).mappings().all()

        rejected_rows = connection.execute(
            text(
                """
                SELECT *
                FROM user_submissions
                WHERE status = 'rejected'
                """
            )
        ).mappings().all()

        approved_count = 0
        rejected_count = 0

        # COPY APPROVED ROWS INTO LANDMARK DATA
        # Turn each approved row’s mapping into a dictionary
        # Insert its id, url, landmark_id, category, name, coordinates, and location
        # fields into training_data
        # Use row_data.get() to retrieve optional fields. This returns None if the field
        # does not exist.
        # Use the source row’s id field (rather than submission_id) to set the copied id
        # The source and target data must be compatible with these values
        # ON CONFLICT DO NOTHING ensures that rows that would trigger a handled
        # uniqueness or exclusion conflict are not inserted; it does not prevent all
        # potential database errors

        for row in approved_rows:
            row_data = dict(row)

            connection.execute(
                text(
                    """
                    INSERT INTO training_data (
                        id,
                        url,
                        landmark_id,
                        category_name,
                        name,
                        lat,
                        lon,
                        city,
                        state,
                        country
                    )
                    VALUES (
                        :id,
                        :url,
                        :landmark_id,
                        :category_name,
                        :name,
                        :lat,
                        :lon,
                        :city,
                        :state,
                        :country
                    )
                    ON CONFLICT DO NOTHING
                    """
                ),
                {
                    "id": row_data.get("id"),
                    "url": row_data.get("url"),
                    "landmark_id": row_data.get("landmark_id"),
                    "category_name": row_data.get("category_name"),
                    "name": row_data.get("name"),
                    "lat": row_data.get("lat"),
                    "lon": row_data.get("lon"),
                    "city": row_data.get("city"),
                    "state": row_data.get("state"),
                    "country": row_data.get("country"),
                },
            )

            # ARCHIVE APPROVED ROWS
            # Insert the same selected landmark fields into migrated_submissions
            # Use ON CONFLICT DO NOTHING here as well
            # Because the archive INSERT does not explicitly specify any fields beyond those
            # explicitly listed, any additional fields will depend on defaults and the
            # migrated_submissions schema
            # After processing both INSERT statements, increment approved_count
            # approved_count counts the number of source rows processed (not newly
            # added rows to training_data) – it will still increment even if an INSERT is
            # skipped due to a conflict

            connection.execute(
                text(
                    """
                    INSERT INTO migrated_submissions (
                        id,
                        url,
                        landmark_id,
                        category_name,
                        name,
                        lat,
                        lon,
                        city,
                        state,
                        country
                    )
                    VALUES (
                        :id,
                        :url,
                        :landmark_id,
                        :category_name,
                        :name,
                        :lat,
                        :lon,
                        :city,
                        :state,
                        :country
                    )
                    ON CONFLICT DO NOTHING
                    """
                ),
                {
                    "id": row_data.get("id"),
                    "url": row_data.get("url"),
                    "landmark_id": row_data.get("landmark_id"),
                    "category_name": row_data.get("category_name"),
                    "name": row_data.get("name"),
                    "lat": row_data.get("lat"),
                    "lon": row_data.get("lon"),
                    "city": row_data.get("city"),
                    "state": row_data.get("state"),
                    "country": row_data.get("country"),
                },
            )

            approved_count += 1

        # ARCHIVE REJECTED ROWS
        # Copy rejected rows into migrated_submissions using the same selected fields
        # Do not insert rejected rows into training_data
        # After processing each source row, use ON CONFLICT DO NOTHING and increment
        # rejected_count, even if an archive insert was skipped due to a conflict
        # Because the explicitly included fields in the archive INSERT do not
        # preserve the original status,

        for row in rejected_rows:
            row_data = dict(row)

            connection.execute(
                text(
                    """
                    INSERT INTO migrated_submissions (
                        id,
                        url,
                        landmark_id,
                        category_name,
                        name,
                        lat,
                        lon,
                        city,
                        state,
                        country
                    )
                    VALUES (
                        :id,
                        :url,
                        :landmark_id,
                        :category_name,
                        :name,
                        :lat,
                        :lon,
                        :city,
                        :state,
                        :country
                    )
                    ON CONFLICT DO NOTHING
                    """
                ),
                {
                    "id": row_data.get("id"),
                    "url": row_data.get("url"),
                    "landmark_id": row_data.get("landmark_id"),
                    "category_name": row_data.get("category_name"),
                    "name": row_data.get("name"),
                    "lat": row_data.get("lat"),
                    "lon": row_data.get("lon"),
                    "city": row_data.get("city"),
                    "state": row_data.get("state"),
                    "country": row_data.get("country"),
                },
            )

            rejected_count += 1

        # REMOVE REVIEWED ROWS AFTER PROCESSING
        # Delete from user_submissions where row matches approved or rejected
        # Use status to perform this final DELETE (not from a list like the SELECTs)
        # This function does not use any explicit locking or concurrency coordination
        # Depending on isolation, during concurrent review activity, the rows that would be targeted by this final DELETE may or may not match the rows retrieved by the earlier SELECTs
        # Additionally, rows that were inserted with conflict-skipped may also be eligible for deletion
        # After successfully completing the transaction, commit the copies and deletions together
        # Return processed-source-row counts as approved_migrated and rejected_archived

        connection.execute(
            text(
                """
                DELETE FROM user_submissions
                WHERE status IN ('approved', 'rejected')
                """
            )
        )

    return {
        "approved_migrated": approved_count,
        "rejected_archived": rejected_count,
    }
