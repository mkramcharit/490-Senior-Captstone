/*
 * SHARED DESTINATION FORMAT
 * Uses shared destination format for both Neon and Image recognition destinations
 * In the frontend, convert a response from a Neon destination into a destination that can be
 * used by the trip planning component
 */

/*
 * SUPPORTED PRESET IDS
 * PRESET_IDS is a set containing the eight known preset ids for featured destinations
 * To check if a given id is supported, use a Set to check if it exists within that set of
 * supported ids
 * These are preset ids defined in the frontend that should not be confused with numeric ids for
 * Neon destinations
 */
const PRESET_IDS = new Set([
  'orlando',
  'tokyo',
  'paris',
  'amazon',
  'rio',
  'new-york',
  'great-wall',
  'amalfi',
]);

/*
 * RESOLVE A PRESET ID
 * First, if the given destination has a supported presetId, use that
 * Otherwise, check to see if the id matches any of the supported ids
 * If neither match a supported preset id, return null
 * Using optional chaining can help to avoid errors when accessing properties of a potentially
 * null or undefined destination
 * Matching is case sensitive
 */
export function presetIdFor(destination) {
  return PRESET_IDS.has(destination?.presetId)
    ? destination.presetId
    : PRESET_IDS.has(destination?.id)
      ? destination.id
      : null;
}

export function destinationFromResponse(data) {
  /*
   * HANDLE UNKNOWN RECOGNITION
   * Returning null when recognition_status is unknown is expected and should not be used as a
   * destination for trip planning
   * The caller can indicate that this is an unknown result without attempting to use trip planning
   */
  if (data?.prediction_status === 'unknown') return null;

  /*
   * REQUIRE A LANDMARK RECORD
   * The destinationFromResponse function extracts a landmark from a response
   * If the landmark is not provided, or if the landmark.id is undefined or null, throw an error
   * The id does not need to be a number and does not need to be validated against a database
   */
  const landmark = data?.landmark;
  if (!landmark || landmark.id === null || landmark.id === undefined) {
    throw new Error('The landmark service did not return a destination.');
  }

  /*
   * VALIDATE A DESTINATION'S LOCATION
   * Extract lat and long from the landmark within the response
   * Do not accept empty strings, out of range values, non-finite values, or missing values
   * Lat must be between -90 and 90 and long must be between -180 and 180
   * Since Number() is used to validate whether these are valid, converting to a number is allowed
   * rather than requiring a specific type
   * When creating a destination using valid lat and long values, use Number() to convert those
   * values
   */
  const lat = landmark.latitude, lng = landmark.longitude;
  if (
    lat === null || lat === undefined || lat === '' ||
    lng === null || lng === undefined || lng === '' ||
    !Number.isFinite(Number(lat)) || !Number.isFinite(Number(lng)) ||
    Math.abs(Number(lat)) > 90 || Math.abs(Number(lng)) > 180
  ) {
    throw new Error('This destination needs valid database coordinates before a trip can be planned.');
  }

  /*
   * SELECT LANDMARK IMAGES
   * The primary images for a landmark are from the landmark within the response (provided by Neon)
   * If there are also landmark_photos, merge those to the landmark.image
   * Use a Set to remove duplicates, blank strings, and non-string values while maintaining the
   * original order (to allow using the first image as the primary image)
   * The returned array is not trimmed of leading/trailing whitespace and this function does not
   * validate URLs, hosts, or images
   * Images from a restaurant or hotel are not used as a replacement for landmark images
   */
  const images = [...new Set(
    [landmark.image, ...(Array.isArray(data.landmark_photos) ? data.landmark_photos : [])]
      .filter(image => typeof image === 'string' && image.trim())
  )];

  /*
   * IDENTIFY FEATURED RESPONSES
   * Responses with data.source being featured are identified as featured responses
   * All other responses are identified as recognition (as indicated in the returned object)
   * Featured responses do not have confidence or recognition mode
   */
  const featured = data.source === 'featured';

  /*
   * VALIDATE SCORES
   * validScore() only accepts valid numbers between 0 and 1 inclusive that are finite and not NaN
   * or string representations of numbers
   * Negative numbers and numbers greater than 1 are rejected
   * This validates the value’s format and range only and does not indicate any statistical
   * validity
   */
  const validScore = value =>
    typeof value === 'number' &&
    Number.isFinite(value) &&
    value >= 0 &&
    value <= 1;

  /*
   * SELECT A CALIBRATED PROBABILITY
   * First, if confidence_probability is not null or undefined at the top level, use that
   * Else use match_details.confidence_probability
   * Only use this as a calibrated probability if the response is not a featured response,
   * confidence_calibrated at the top level is true, and the probability is valid according to
   * validScore()
   * Having confidence_probability only within the match_details object does not mean that it is
   * calibrated
   */
  const probability = data.confidence_probability ?? data.match_details?.confidence_probability;
  const calibrated = !featured && data.confidence_calibrated === true && validScore(probability);

  /*
   * SELECT A RAW MATCH SCORE
   * First try using match_score, then match_details.match_score, then confidence
   * Using nullish coalescing will retain a valid zero value
   * Additionally, if the value is not null but invalid, it should be retained rather than
   * defaulting to the next value
   * If using a calibrated probability, use the calibrated probability; otherwise, use the raw
   * score
   * Before rendering this score, validate it
   */
  const rawScore = data.match_score ?? data.match_details?.match_score ?? data.confidence;
  const score = calibrated ? probability : rawScore;

  /*
   * FORMAT CATEGORY
   * Convert category_name into text by removing one instance of Category: at the start (case-
   * insensitively) and replacing underscores with spaces
   * If this results in an empty string, set the value to Landmark
   * This function does not trim whitespace, remove duplicate prefixes, or format categories
   * according to the database
   */
  const category = String(landmark.category_name || '')
    .replace(/^Category:/i, '')
    .replaceAll('_', ' ') || 'Landmark';

  /*
   * RETURN THE SHARED DESTINATION
   * Return a destination object that can be used by the React component
   * This function extracts values from a response, validates and selects some values, and formats
   * others for display
   * This function does not fully validate destinations, write them to storage, or make any
   * requests or interact with Neon
   */
  return {
    /*
     * FRONTEND AND DATABASE IDS
     * Using the format landmark-{landmark.id}, create a frontend id
     * For the database id, store landmarkId as is
     * If the response is featured, copy preset_id to presetId; otherwise, store null
     * This function does not validate that the preset_id within the response exists within
     * PRESET_IDS
     */
    id: `landmark-${landmark.id}`,
    landmarkId: landmark.id,
    presetId: featured ? data.preset_id : null,
    source: featured ? 'featured' : 'recognition',

    /*
     * NAME AND LOCATION FIELDS
     * Extract the landmark name, country, state, and city to include within the destination
     * For countryName, simply use the country from the response
     * For country, combine any truthy country, state, and city fields using commas as a separator
     * For lat and lng, store the numeric latitude and longitude, respectively
     * Both stored as expected by the frontend
     */
    name: landmark.name,
    city: landmark.city,
    state: landmark.state,
    countryName: landmark.country,
    country: [landmark.city, landmark.state, landmark.country].filter(Boolean).join(', '),
    lat: Number(lat),
    lng: Number(lng),

    /*
     * DISPLAY CONFIDENCE
     * If the response is not featured and a valid score was selected, multiply by 100 and round to
     * the nearest integer
     * Otherwise, store confidence as null
     * Store confidenceCalibrated as the selected calibration
     * Using a raw score does not indicate the accuracy of a recognition
     */
    confidence: !featured && validScore(score) ? Math.round(score * 100) : null,
    confidenceCalibrated: calibrated,

    /*
     * CONFIDENCE LABEL AND DESCRIPTION
     * If a calibrated probability was selected, use Estimated confidence; otherwise use Match
     * confidence
     * When using a calibrated probability, the description indicates the estimated probability of
     * being correct for images that are similar to those used for calibration
     * When not using a calibrated probability, the description describes similarity to images and
     * indicates that this is not a verified probability of being correct
     * These labels and descriptions are defined here while score and calibration are pulled from the
     * response
     * This function does not provide any calibration to a model or verify that all raw scores are
     * calculated the same
     */
    confidenceLabel: calibrated ? 'Estimated confidence' : 'Match confidence',
    confidenceDescription: calibrated
      ? 'Estimated correctness probability for photos comparable to the calibration set.'
      : 'Visual similarity to the closest reference image; not a verified probability of correctness.',

    /*
     * INDEX INFORMATION
     * If match_details contains index_info and that value is truthy, store that value
     * Otherwise store null
     * This function does not use index_info at the top level
     */
    indexInfo: data.match_details?.index_info || null,

    /*
     * MAIN IMAGE AND GALLERY
     * Store hero and experienceImage as the first image that was kept; if no images are kept, store
     * an empty string
     * Store galleryImages as an array of all kept images
     * Store kicker and categoryName as the formatted category
     */
    hero: images[0] || '',
    experienceImage: images[0] || '',
    categoryName: category,
    kicker: category,

    /*
     * SUMMARY AND RECOGNITION MODE
     * Generate a short summary based on the name of the landmark
     * If the response is a recognition response, store recognition_mode from the response into
     * recognitionMode
     * If it is a featured response, store null within recognitionMode
     * This function does not conduct any recognition of images
     */
    summary: `Explore ${landmark.name}, build your plan, and discover nearby places.`,
    recognitionMode: featured ? null : data.recognition_mode,
    galleryImages: images,

    /*
     * NEARBY LANDMARKS
     * If nearby_landmarks exists and is truthy, store that
     * Otherwise store an empty array
     * This function does not verify that nearby_landmarks exists or its contents are an array
     */
    nearbyLandmarks: data.nearby_landmarks || [],

    /*
     * TRIP SERVICE RESULTS
     * If hotel_search exists and is truthy, pull that from trip_suggestions
     * Otherwise store null
     * If restaurant_search exists and is truthy, pull that from trip_suggestions
     * Otherwise store null
     * Using optional chaining allows handling when trip_suggestions is not available
     * This function does not validate or make any of these objects requests
     */
    hotelSearch: data.trip_suggestions?.hotel_search || null,
    restaurantSearch: data.trip_suggestions?.restaurant_search || null,
  };
}