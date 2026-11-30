"""Resolve every map/gallery preset to its intended Neon landmark.

Names may use spaces, underscores, accents, or a translated landmark name.
Landmark IDs and photos always come from Neon. A confirmed landmark with
missing coordinates can use its preset's approximate geographic anchor;
that source is explicitly recorded in the response. Unrelated landmarks
and locations outside the intended region are never substituted.
"""
# RESOLVE FEATURED DESTINATION
# Uses Neon’s database to resolve preset keys to matching landmark entries.
# Provides search aliases and approximate location anchors rather than
# hardcoded IDs or placeholder images.
# This module does not interact with the database - it relies on the caller to
# provide search and lookup functions.
# If coordinates are not available, a confirmed entry may use an approximate
# anchor. In this case, its payload will indicate that it fallbacks using
# coordinates_source=curated_anchor.
# No image recognition or match scoring occurs when resolving a featured
# destination.

# IMPORTS
# inspect inspects the nearby helper’s signature before using its arguments
# math ensures that converted coordinates are finite
# re normalizes punctuation and category prefixes in names
# threading uses a lock to protect shared cache operations
# time.monotonic measures time to determine cache expiry
# unicodedata breaks down Unicode strings to identify accent marks
# OrderedDict allows moving cache items to the end and removing the oldest
# entry
# Mapping accepts dictionary-like outputs from injected database helpers

import inspect
import math
import re
import threading
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Mapping


# PRESET DEFINITIONS
# PRESETS contains a mapping between supported keys and associated search
# queries, approximate location anchors, supported city names as evidence of
# location, and country labels as evidence of location.
# The supported keys are orlando, tokyo, paris, amazon, rio, new-york,
# great-wall, and amalfi.
# Supported aliases are localized names, translated names, and alternate
# spelling variations
# Location anchors are latitude/longitude pairs in degrees (not actual database
# coordinates)
# orlando uses searches related to Magic Kingdom and Cinderella Castle names
# tokyo uses Tokyo Tower
# paris uses the Eiffel Tower
# amazon uses the Amazon Theatre in Manaus (not a generic rainforest)
# rio uses Christ the Redeemer
# new-york uses the Statue of Liberty
# great-wall uses both the Mutianyu and general Great Wall variations near
# the selected anchor
# amalfi uses Amalfi Cathedral and its variations

PRESETS = {
    'orlando': {
        'queries': ['Cinderella Castle', 'Magic Kingdom', 'Walt Disney World', 'Disney World'],
        'center': (28.42, -81.58), 'countries': ['USA', 'United States', 'United States of America', 'US'],
        'cities': ['Orlando', 'Bay Lake', 'Lake Buena Vista'],
    },
    'tokyo': {
        'queries': ['Tokyo Tower', 'Tokyo-tower', '東京タワー'],
        'center': (35.66, 139.75), 'countries': ['Japan', 'JP', '日本'], 'cities': ['Tokyo', 'Minato'],
    },
    'paris': {
        'queries': ['Eiffel Tower', 'Tour Eiffel', 'La Tour Eiffel'],
        'center': (48.86, 2.29), 'countries': ['France', 'FR'], 'cities': ['Paris'],
    },
    'amazon': {
        'queries': ['Amazon Theatre', 'Teatro Amazonas', 'Amazonas Theatre', 'Amazon Theater', 'Amazonas Theater'],
        'center': (-3.13, -60.02), 'countries': ['Brazil', 'Brasil', 'BR'], 'cities': ['Manaus'],
    },
    'rio': {
        'queries': ['Christ the Redeemer', 'Cristo Redentor', 'Christ Redeemer', 'Corcovado'],
        'center': (-22.95, -43.21), 'countries': ['Brazil', 'Brasil', 'BR'], 'cities': ['Rio de Janeiro'],
    },
    'new-york': {
        'queries': ['Statue of Liberty', 'Liberty Enlightening the World', 'Statue de la Liberte'],
        'center': (40.69, -74.04), 'countries': ['USA', 'United States', 'United States of America', 'US'],
        'cities': ['New York', 'New York City', 'NYC', 'Liberty Island'],
    },
    'great-wall': {
        'queries': ['Mutianyu', 'Great Wall of China', 'Great Wall', '万里长城'],
        'center': (40.43, 116.57), 'countries': ['China', 'CN', 'People\'s Republic of China'],
        'cities': ['Beijing', 'Huairou'],
    },
    'amalfi': {
        'queries': ['Amalfi Cathedral', 'Duomo di Amalfi', 'Cathedral of Amalfi', 'Cattedrale di Sant Andrea'],
        'center': (40.63, 14.60), 'countries': ['Italy', 'Italia', 'IT'], 'cities': ['Amalfi'],
    },
}

# SHARED CACHE AND LOCK
# A process-local OrderedDict caches resolved destination payloads using
# the preset as the key.
# A shared Lock protects reads, changing the order of cached items, writing to
# the cache, and evicting items.
# Each Python process has its own cache and lock.
# Building a payload and performing database searches are outside the lock,
# meaning multiple cache misses could result in duplicate resolution work

_cache = OrderedDict()
_lock = threading.Lock()


# FEATURED DESTINATION ERROR
# FeaturedUnavailable is a subclass of ValueError used to indicate that
# a requested preset is either unknown or cannot be matched to an appropriate
# database entry.
# It is the caller’s responsibility to convert this into a response to be
# sent to the client.
# This module does not assign HTTP status codes

class FeaturedUnavailable(ValueError):
    pass


# NORMALIZE NAMES AND LOCATION LABELS
# Falsey values become empty strings and other values become text
# Apply NFKD normalization, then strip off combining marks to handle Latin
# accents
# This is normalization, not translation or converting between scripts
# Remove any repeated Category: prefixes at the beginning, ignoring case and
# allowing whitespace before and after the colon and prefix
# Replace any underscores with spaces, and convert any remaining non-word
# sequences into spaces
# Keep Unicode word characters so localized aliases still match
# Apply casefold and trim whitespace before and after
# Regex already handles collapsing any repeated spaces originally in the input

def words(value):
    """Normalize separators, case, category prefixes, and Latin accents."""
    value = unicodedata.normalize('NFKD', str(value or ''))
    value = ''.join(char for char in value if not unicodedata.combining(char))
    value = re.sub(r'^\s*(?:category\s*:\s*)+', '', value, flags=re.I)
    return re.sub(r'[^\w]+', ' ', value.replace('_', ' '), flags=re.UNICODE).casefold().strip()


# CHECK A COMPLETE PHRASE
# Return False if the phrase is empty
# Both strings should be padded with spaces before checking whether the phrase
# is contained
# This prevents matching only a portion of a word as the name
# Typically, callers provide normalized values using words()

def phrase_in(phrase, value):
    return bool(phrase) and (' ' + phrase + ' ') in (' ' + value + ' ')


# VALIDATE A SINGLE COORDINATE
# Reject empty values, booleans, and string-only values containing whitespace
# Try to convert other values to floats - return None if conversion fails
# Reject infinite values, NaN, and values outside the provided absolute bound
# Latitude’s bound is 90 (including the bound itself), while longitude’s is 180
# (including itself)
# Using None instead of throwing an error indicates invalid coordinates

def coordinate(value, bound):
    if value is None or isinstance(value, bool) or (isinstance(value, str) and not value.strip()):
        return None
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return result if math.isfinite(result) and abs(result) <= bound else None


# SCORE A CANDIDATE NAME
# Normalize both category_name and the candidate’s name, then compare
# aliases
# Score an exact match of the name as 100, and an exact match of category as
# 90
# Score a complete alias within the name as 75 or within the category as
# 65
# If neither name nor category matches the alias, return zero
# Return the highest score among all aliases
# These are score values based on rules (not probabilities or model confidence)
# This helper assumes the provided list of aliases is non-empty

def match_rank(row, aliases):
    name, category = words(row.get('name')), words(row.get('category_name'))
    return max((100 if name == alias else 90 if category == alias
                else 75 if phrase_in(alias, name) else 65 if phrase_in(alias, category) else 0)
               for alias in aliases)


# VALIDATE THE REQUESTED PRESET
# Obtain the preset configuration and immediately reject unknown keys
# Normalize aliases and remove duplicates while maintaining their original order
# Keep original aliases for searching the database so that alternate names and
# languages can be used by the search helper

def choose_landmark(preset_id, search, lookup):
    config = PRESETS.get(preset_id)
    if config is None:
        raise FeaturedUnavailable('This featured destination is not available.')

    aliases = list(dict.fromkeys(words(query) for query in config['queries']))
    # BUILD DATABASE SEARCH VARIANTS
    # Search using both the original alias and the version with spaces converted
    # to underscores
    # Remove duplicate variants while maintaining original order
    # The injected search helper is expected to handle its own parameter binding
    # to the database; this module does not build database queries
    # Using multiple searches increases the chance of finding results while
    # comparing later reduces the chance of accepting matches

    queries = list(dict.fromkeys(variant for alias in config['queries']
                                for variant in (alias, alias.replace(' ', '_'))))
    # COLLECT MATCHING CANDIDATES
    # Treat falsey search results as empty result lists
    # Skip results that are not mappings or that lack a landmark_id
    # Before processing each accepted mapping, convert it into a standard
    # dictionary
    # Compare the normalized name and category to the normalized preset aliases
    # Skip results in which neither name nor category match an alias
    # Convert landmark_id to an integer and skip IDs if an error was handled during conversion
    # This does not explicitly reject booleans or any non-int values that
    # could be converted

    candidates = {}
    for query in queries:
        for original in search(query) or []:
            if not isinstance(original, Mapping) or original.get('landmark_id') is None:
                continue
            row = dict(original)
            rank = match_rank(row, aliases)
            if not rank:
                continue
            try:
                identity = int(row['landmark_id'])
            except (ValueError, TypeError, OverflowError):
                continue
            # KEEP THE STRONGEST ROW PER LANDMARK
            # Group by the converted database ID to combine matching photo and search rows
            # Only update the stored row if a subsequent row has a higher match score
            # When scores are equal, the first stored summary for that ID will be retained
            # This score is based on search results before combining detailed results

            if identity not in candidates or rank > candidates[identity][0]:
                candidates[identity] = (rank, row)

    # LIMIT DETAILED LOOKUPS
    # Obtain the preset’s anchor longitude and latitude
    # Sort by descending match score and ascending numeric ID
    # Only perform detailed lookups on the first 24 results to limit work
    # Skip results that are empty or not mappings

    anchor_lat, anchor_lon = config['center']
    possible = []
    for identity, (rank, summary) in sorted(candidates.items(), key=lambda item: (-item[1][0], item[0]))[:24]:
        detail = lookup(identity)
        if not isinstance(detail, Mapping) or not detail:
            continue
        # MERGE SUMMARY AND DETAIL FIELDS
        # Start with the search result and override fields using values from the
        # detailed lookup that are neither empty strings nor None
        # Values like 0 are still allowed to override the summary
        # Ensure that the merged landmark_id still converts to the candidate’s ID
        # Reject if the ID is neither valid nor consistent
        # This score is not recalculated after merging

        row = {**summary, **{key: value for key, value in dict(detail).items()
                            if value is not None and value != ''}}
        try:
            if int(row.get('landmark_id')) != identity:
                continue
        except (ValueError, TypeError, OverflowError):
            continue
        # REJECT COORDINATES OUTSIDE THE PRESET REGION
        # Use coordinate() to independently validate longitude and latitude
        # Reject any valid latitude that is more than two degrees from the anchor
        # latitude
        # Reject any valid longitude that is more than two wrapped degrees from the
        # anchor longitude
        # Wrap the longitude difference across the 180/-180 boundary before
        # comparison
        # This creates a rectangular region based around the anchor in degrees rather
        # than a radius in kilometers
        # Do not override valid coordinates in an outside region to make them appear valid

        lat = coordinate(row.get('lat'), 90)
        lon = coordinate(row.get('lon'), 180)
        if lat is not None and abs(lat - anchor_lat) > 2:
            continue
        if lon is not None and abs((lon - anchor_lon + 180) % 360 - 180) > 2:
            continue
        # REQUIRE EVIDENCE BEFORE FILLING MISSING COORDINATES
        # If both coordinates are valid, default to using database as the
        # coordinates_source
        # Otherwise, if either coordinate is missing or invalid, normalize the city and
        # country labels
        # A country match will only be accepted if it matches a configured normalized
        # country label
        # A city match will only be accepted if a configured normalized city phrase
        # is found within the stored city
        # Only accept a score of at least 90, indicating an exact match of the name or
        # category
        # A non-empty country label will be rejected if it does not match the
        # accepted countries even if the city label does match
        # At least one of the country or city labels must also match
        # Using only partial name matches alone will not be sufficient to accept
        # an approximate anchor

        source = 'database'
        if lat is None or lon is None:
            country = words(row.get('country'))
            city = words(row.get('city'))
            country_matches = country in {words(value) for value in config['countries']}
            city_matches = any(phrase_in(words(value), city) for value in config['cities'])
            if rank < 90 or (country and not country_matches) or not (country_matches or city_matches):
                continue
            # FILL ONLY MISSING COORDINATES
            # Retain any already-valid coordinate that passed the region check
            # Only fill in missing latitude and/or longitude based on the configured anchor
            # If either coordinate was filled in as a fallback, use curated_anchor for
            # both coordinates
            # Store the final coordinates and source in the candidate row

            lat = anchor_lat if lat is None else lat
            lon = anchor_lon if lon is None else lon
            source = 'curated_anchor'
        row['lat'], row['lon'] = lat, lon
        row['coordinates_source'] = source
        # ORDER ACCEPTABLE CANDIDATES
        # Calculate squared latitude and wrapped-longitude differences from the
        # anchor
        # This is a heuristic based on degrees, not kilometers
        # Prioritize using database coordinates over those based on the anchor
        # Within that, order by strongest score, closest heuristic distance, and ID
        # Store the row along with these ordering values

        distance = (lat - anchor_lat) ** 2 + ((lon - anchor_lon + 180) % 360 - 180) ** 2
        possible.append((source != 'database', -rank, distance, identity, row))

    # REPORT AN UNRESOLVABLE PRESET
    # If no candidate matches based on location and matching rules,
    # raise FeaturedUnavailable.
    # The message requests an appropriate Neon entry with valid coordinates, or
    # an exact match (name or category) that can be filled in with country or
    # city evidence if needed.
    # Do not silently replace with another featured destination.
    # Otherwise, sort the accepted destinations and return the highest-priority
    # entry
    # Errors from injected search or lookup functions are not handled in this
    # module

    if not possible:
        raise FeaturedUnavailable(
            f'The {preset_id} featured destination needs a matching Neon landmark with valid '
            'coordinates, or an exact landmark name/category and matching country or city. '
            'Check this preset’s landmark record in the database.'
        )
    possible.sort(key=lambda item: item[:4])
    return possible[0][4]


# BUILD THE FEATURED DESTINATION PAYLOAD
# Convert the selected landmark ID to int
# If it has a stored name, use that; otherwise, use a name derived from
# category_name by stripping off the literal Category: prefix and replacing
# underscores with spaces
# If neither of these provides a usable name, use Featured landmark
# This name handling is distinct from the more robust words() matching helper

def destination_payload(row, preset_id, photos, nearby):
    identity = int(row['landmark_id'])
    name = row.get('name') or str(row.get('category_name') or '').replace('Category:', '').replace('_', ' ') or 'Featured landmark'
    # LOAD DATABASE PHOTO URLS
    # Request up to five photo URLs based on the selected landmark ID from the
    # injected photos helper
    # Only keep string values that contain non-whitespace content
    # Preserve the returned URLs as text; this comprehension does not trim or
    # deduplicate them
    # Use the selected row’s truthy url as the primary photo; otherwise, use
    # the first of the filtered photo URLs (or None if none exist)
    # These photos are pulled from helper function results, not replaced with
    # placeholder images
    # Convert the final latitude and longitude to floats for the returned payload
    # Issues converting or loading photos are not handled within the optional-nearby
    # try block and may be passed back to the caller

    urls = [url for url in photos(landmark_id=identity, limit=5) if isinstance(url, str) and url.strip()]
    image = row.get('url') or (urls[0] if urls else None)
    lat, lon = float(row['lat']), float(row['lon'])
    neighbors = []
    try:
        # ADAPT TO THE NEARBY HELPER’S PARAMETERS
        # Prepare coordinates, the current landmark ID, an optional exclusion
        # parameter, a limit of four, and a search radius of 600 kilometers
        # Use inspect to determine what keyword arguments the helper accepts
        # If the helper has a **kwargs parameter, provide all options as a mapping
        # Otherwise, only provide those parameters whose names are listed in the
        # helper’s signature
        # Bind the selected parameters and call the helper to confirm compatibility
        # Although examining a function’s signature does not guarantee compatibility,
        # optional-nearby will handle any failures

        options = {'lat': lat, 'lon': lon, 'landmark_id': identity, 'exclude_landmark_id': identity,
                   'limit': 4, 'max_distance_km': 600.0}
        signature = inspect.signature(nearby)
        kwargs = options if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in signature.parameters.values()) else {key: value for key, value in options.items() if key in signature.parameters}
        signature.bind(**kwargs)
        # FORMAT UP TO THREE NEARBY LANDMARKS
        # Treat a falsey nearby result as empty
        # Skip results whose landmark ID matches the current destination (after
        # converting both values to strings)
        # Rename fields to the expected format in the payload: id, name, latitude,
        # longitude, and image
        # Also include country, state, city, and distance_km
        # If the result lacks a truthy name, generate one from its category_name
        # Only return up to three recommendations even though four were requested
        # This loop does not deduplicate other landmark IDs or independently verify
        # their images or coordinates

        for item in nearby(**kwargs) or []:
            if str(item.get('landmark_id')) == str(identity):
                continue
            neighbors.append({'id': item['landmark_id'], 'name': item.get('name') or str(item.get('category_name') or '').replace('Category:', '').replace('_', ' '),
                'city': item.get('city'), 'state': item.get('state'), 'country': item.get('country'),
                'latitude': item.get('lat'), 'longitude': item.get('lon'), 'image': item.get('url'),
                'distance_km': item.get('distance_km')})
            if len(neighbors) == 3:
                break
    # KEEP NEARBY RECOMMENDATIONS OPTIONAL
    # Handle errors during signature analysis, the nearby call, and field
    # formatting
    # Set neighbors to an empty list so an error during nearby recommendations
    # does not stop returning the otherwise correct featured destination
    # Any added recommendations prior to an error will also be discarded in
    # this block
    # This block does not log or expose the caught error

    except Exception:
        neighbors = []
    # DISTINGUISH FEATURED SELECTIONS FROM RECOGNITION
    # Return preset_id as requested along with source=featured
    # Because no image recognition occurs when selecting a preset, both
    # recognition_mode and confidence are set to None
    # Rather than assigning a calibrated score, set confidence_calibrated to
    # False
    # Include coordinates_source (defaulting to database if not set in the
    # selected row)
    # Include both the landmark object and nearby_landmarks, along with
    # filtered landmark_photos
    # The landmark object contains the actual ID, display name, location, and
    # image

    return {'source': 'featured', 'preset_id': preset_id, 'confidence': None,
            'recognition_mode': None, 'confidence_calibrated': False,
            'coordinates_source': row.get('coordinates_source', 'database'),
            'landmark': {'id': identity, 'name': name, 'category_name': row.get('category_name'),
                'city': row.get('city'), 'state': row.get('state'), 'country': row.get('country'),
                'latitude': lat, 'longitude': lon, 'image': image},
            'landmark_photos': urls, 'nearby_landmarks': neighbors}


# RESOLVE A FEATURED DESTINATION WITH CACHING
# First, check if preset_id is valid before attempting to get from the cache or using the injected helper.
# While holding a lock on the cache, see if something already exists with that preset_id.
# Data in the cache consists of the payload that was previously created and an expiry time.
# Only use the cached data if the expiry time is greater than time.monotonic()
# When returning data as a cache hit, place it at the end of the OrderedDict
# Return the payload (do not defensively copy it)
# Do not modify this dictionary as it may be used again for future lookups

def get_featured_destination(preset_id, search, lookup, photos, nearby):
    if preset_id not in PRESETS:
        raise FeaturedUnavailable('This featured destination is not available.')
    with _lock:
        cached = _cache.get(preset_id)
        if cached and cached[0] > time.monotonic():
            _cache.move_to_end(preset_id)
            return cached[1]
    # BUILD A FRESH PAYLOAD AFTER A CACHE MISS
    # Before attempting to find the landmark, get nearby recommendations, load photos, and look up the helper,
    # release the cache lock first
    # If a fresh resolution cannot be created, no expired data will be returned as a fallback
    # Because only preset_id is stored as part of the cache key, the same data can remain in the cache even if the helper or the data it uses is modified until expiry

    row = choose_landmark(preset_id, search, lookup)
    payload = destination_payload(row, preset_id, photos, nearby)
    # STORE AND BOUND THE CACHE
    # After creating the payload, set it back in the cache using a 600-second expiry by getting another lock.
    # Use a time reference based on when the data was placed in the cache (after creation)
    # If there are more items in the cache than were defined as presets, delete the item at index 0
    # Although returning a cache hit places an item at the end of the OrderedDict, simply setting a key in that dictionary to a new value is not considered placing that key at the end
    # Instead of actively being removed, when accessed expired items will be overwritten
    # Because a resolution failure will not generate a new successful cached item
    # After storing the payload, return it

    with _lock:
        _cache[preset_id] = (time.monotonic() + 600, payload)
        while len(_cache) > len(PRESETS):
            _cache.popitem(last=False)
    return payload
