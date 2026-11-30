/*
 * HOTEL RESULTS
 *
 * Display nearby hotels for a given destination using search results from the backend.
 *
 * For uploaded destinations, use Neon's coordinates to perform an initial hotel search. For destinations
 * without an initial hotel search, use GET /api/hotels with radius changes and retries. The browser
 * communicates with the backend, but the Geoapify API key is not used.
 */
/*
 * IMPORTS
 *
 * Use React to create the component. Use useState to manage component state. Use useEffect to perform
 * requests, clean up, manage automatic retries and reset state. Use icons from lucide-react called
 * Hotel, MapPin, Search and ExternalLink. Import styles from hotels.css.
 */
import React, { useEffect, useState } from 'react';
import { Hotel, MapPin, Search, ExternalLink } from 'lucide-react';
import './hotels.css';

/*
 * HOTEL PHOTO COMPONENT
 *
 * Receive a hotel object and a callback function to be called on failure. Use failed to track whether the
 * photo failed to load. Whenever hotel.image changes, set failed to false. Use a React fragment to
 * contain both the photo and (optionally) the attribution. Use lazy loading to load an image with the
 * hotel name as the alt text. Set the referrerPolicy to no-referrer to ensure that when the image
 * loads, it does not send a Referer header. If the image fails to load, set failed to true and pass the
 * url to the parent component. The parent component will then remove all cards with that url from the
 * results. If no image is available, display the Hotel icon with Photo unavailable. Due to how the
 * parent removes the card, this fallback may briefly be visible before being removed.
 */
function HotelPhoto({ hotel, onFailure }) {
  const [failed, setFailed] = useState(false);
  useEffect(() => setFailed(false), [hotel.image]);
  return <><div className="hotel-result-card__photo">
    {hotel.image && !failed
      ? <img src={hotel.image} alt={hotel.name} loading="lazy" referrerPolicy="no-referrer" onError={() => { setFailed(true); onFailure(hotel.image); }}/>
      : <div className="hotel-result-card__photo-fallback"><Hotel size={34}/><span>Photo unavailable</span></div>}
    {/*
     * PHOTO SOURCE LINK
     *
     * If the hotel has an unfailed image_source field which begins with an appropriate HTTP or HTTPS
     * prefix, display Photo source. Clicking this will open the source in a new tab using noopener
     * noreferrer. Use a regular expression to match the intended HTTP or HTTPS prefix. Note that checking
     * for a prefix does not ensure the photo comes from a specific website.
     */}
    {hotel.image && !failed && hotel.image_source && /^https?:\/\//.test(hotel.image_source) && <a href={hotel.image_source} target="_blank" rel="noopener noreferrer">Photo source</a>}
  </div>
    {/*
     * WIKIMEDIA COMMONS ATTRIBUTION
     *
     * If the hotel has an unfailed image and its image_provider is set to Wikimedia Commons, display the
     * image title (or fallback title if no image title is available), author and license. If an
     * image_license_url exists, display the license as a link; otherwise, display as text. Note that this
     * photo is from Wikimedia Commons and has been cropped. React will render the provided title,
     * author and license as text. Note that this attribution does not independently verify the link URLs
     * in the response.
     */}
    {hotel.image && !failed && hotel.image_provider === 'Wikimedia Commons' && <div className="hotel-photo-credit">
      <a href={hotel.image_source} target="_blank" rel="noopener noreferrer">{hotel.image_title || 'Hotel photo'}</a>
      <span>Photo: {hotel.image_author}</span>
      {hotel.image_license_url
        ? <a href={hotel.image_license_url} target="_blank" rel="noopener noreferrer">{hotel.image_license}</a>
        : <span>{hotel.image_license}</span>}
      <span>Wikimedia Commons · cropped to fit</span>
    </div>}
  </>;
}

/*
 * COMPONENT INPUTS
 *
 * HotelResults receives a destination and apiBaseUrl from its parent component. The destination
 * object should exist and contains a name, a lng field containing longitude, a lat field containing
 * latitude and (optionally) a hotelSearch result.
 */
/*
 * SCOPE OF THIS COMPONENT
 *
 * This component performs hotel requests, filters the results and displays the results and
 * attribution information for photos. Services that support this component include hotel discovery,
 * estimating distance, matching photos and providing information about the providers (and any
 * server-side caching). These comments explain the code provided. Due to past pasting of JSX, URLs
 * and regular expressions, some sections were corrupted and have been corrected.
 */
export default function HotelResults({ destination, apiBaseUrl }) {
  /*
   * LOCAL STATE
   *
   * Start with radius being 5000 meters. Start with search being destination.hotelSearch if this exists,
   * otherwise null. Start with loading being true if there is no truthy initial hotelSearch.
   * Start with filter being an empty string to be used locally to filter the results by name.
   * Start with retry being 0 to track automatic retries. Start with failedImages being an empty Set
   * of image URLs.
   */
  const [radius, setRadius] = useState(5000);
  const [search, setSearch] = useState(destination.hotelSearch || null);
  const [loading, setLoading] = useState(!destination.hotelSearch);
  const [filter, setFilter] = useState('');
  const [retry, setRetry] = useState(0);
  const [failedImages, setFailedImages] = useState(() => new Set());

  /*
   * TRACK FAILED IMAGES
   *
   * Whenever search changes, reset failedImages. Whenever an image fails to load, construct a new Set
   * containing all previously-failed image URLs plus the currently-failed image URL. Creating a new Set
   * will allow React to detect a change. If multiple hotels share the same failed image URL, all
   * cards with that URL will be omitted.
   */
  useEffect(() => setFailedImages(new Set()), [search]);
  const hideFailedImage = url => setFailedImages(previous => new Set([...previous, url]));

  /*
   * RESET FOR A NEW LOCATION
   *
   * Whenever coordinates or longitude change, reset retry to 0 and reset the filter for hotel names.
   * This does not trigger based on changes to hotelSearch, radius or apiBaseUrl, or failed images.
   * Because of this, this effect will not provide a new retry count when the radius changes.
   */
  useEffect(() => {
    setRetry(0);
    setFilter('');
  }, [destination.lat, destination.lng]);

  /*
   * AUTOMATIC RETRIES
   *
   * After loading is complete, if the search has an error status of error, timeout or provider_error,
   * and there have been fewer than two retries, perform another search. The first retry will wait two
   * seconds and the second will wait four seconds. Incrementing retry will cause the request effect to
   * execute again. When cleaning up the retry effect, cancel the timer. There is no need for a button to
   * initiate a search. This effect will not retry other statuses.
   */
  useEffect(() => {
    if (loading || retry >= 2 || !['error', 'timeout', 'provider_error'].includes(search?.status)) return;
    const timer = setTimeout(() => setRetry(count => count + 1), 2000 * (retry + 1));
    return () => clearTimeout(timer);
  }, [loading, search?.status, retry]);

  /*
   * VALIDATE DESTINATION COORDINATES
   *
   * Before converting to a number, reject empty strings, null and undefined. Ensure both lat and lng are
   * valid numbers using Number(). Ensure they are finite and in the correct ranges: latitude should be
   * between -90 and 90 and longitude should be between -180 and 180. This will prevent an empty string,
   * null or undefined from being converted to the assumed 0,0 coordinate. Other values returned by
   * Number() may also be acceptable. Note that this is not a strict type check.
   */
  const valid = destination.lat !== null && destination.lat !== undefined && destination.lat !== '' &&
    destination.lng !== null && destination.lng !== undefined && destination.lng !== '' &&
    Number.isFinite(Number(destination.lat)) && Number.isFinite(Number(destination.lng)) &&
    Math.abs(Number(destination.lat)) <= 90 && Math.abs(Number(destination.lng)) <= 180;

  useEffect(() => {
    /*
     * HANDLE MISSING COORDINATES
     *
     * If coordinates are not valid, stop loading and store a missing_coordinates result consisting of an
     * empty array of hotels and a message. No hotel request should be performed.
     */
    if (!valid) {
      setLoading(false);
      setSearch({ status: 'missing_coordinates', hotels: [], message: 'This destination needs valid coordinates before nearby hotels can be found.' });
      return;
    }
    /*
     * REUSE THE INITIAL HOTEL SEARCH
     *
     * If the radius is 5000 meters, retry is 0 and destination.hotelSearch is truthy, reuse that initial
     * hotel search and stop loading without performing a request. This will avoid performing a duplicate
     * request by reusing the automatic hotel search provided along with a prediction. Because this
     * reused search is not checked by the error handling code below (which validates the HTTP response),
     * this initial hotel search can also be reused by returning to the default radius.
     */
    if (radius === 5000 && retry === 0 && destination.hotelSearch) {
      setSearch(destination.hotelSearch);
      setLoading(false);
      return;
    }
    /*
     * START A HOTEL REQUEST
     *
     * Create an AbortController, set loading to true and clear the current search. Create a URLSearchParams
     * with encoded destination coordinates, radius_m and a limit of three. Send a GET request to
     * /api/hotels under apiBaseUrl using the controller’s signal.
     */
    const controller = new AbortController();
    setLoading(true);
    setSearch(null);
    const params = new URLSearchParams({ lat: destination.lat, lon: destination.lng, radius_m: radius, limit: 3 });
    fetch(`${apiBaseUrl}/api/hotels?${params}`, { signal: controller.signal })
      .then(async response => {
        /*
         * PARSE AND VALIDATE THE RESPONSE
         *
         * Attempt to parse the response as JSON; if not possible, use null. For an unsuccessful response,
         * throw an error with a detail field if the detail is a string, otherwise use a generic hotel search
         * error message. For a successful response, ensure the response has a hotels field that is an array.
         * This does not validate the contents of that array, nor does it require the response to have a status
         * of ok. This response can be successful and later result in a provider-status message.
         */
        const data = await response.json().catch(() => null);
        if (!response.ok) throw new Error(typeof data?.detail === 'string' ? data.detail : 'Hotel search could not finish. Please try again later.');
        if (!Array.isArray(data?.hotels)) throw new Error('Hotel search returned an unexpected response.');
        return data;
      })
      /*
       * STORE RESULTS AND HANDLE REQUEST ERRORS
       *
       * If the response is successful, pass it to setSearch. If the request fails and has not been cancelled,
       * store a status error, an empty array of hotels and a message. Responses of TypeError will use the
       * backend-connectivity error message; all other errors will use the error message. A TypeError is not
       * necessarily a network error. The backend-connectivity error message assumes the backend is running
       * on port 8000. Unless the request has not been cancelled, do not stop loading in finally.
       */
      .then(setSearch)
      .catch(error => {
        if (!controller.signal.aborted) setSearch({ status: 'error', hotels: [], message: error instanceof TypeError ? 'Cannot reach the hotel service. Check that the backend is running on port 8000.' : error.message });
      })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    /*
     * REQUEST CLEANUP AND DEPENDENCIES
     *
     * During effect cleanup, clean up the request if any of the following change: coordinates, hotelSearch,
     * radius, retry, coordinate validity or apiBaseUrl. Both the loading and error handlers check the
     * abort signal. While the successful .then(setSearch) handler does not explicitly check the signal,
     * only cancelling does not guarantee that an already-resolved stale response will not update state.
     */
    return () => controller.abort();
  }, [destination.lat, destination.lng, destination.hotelSearch, radius, retry, valid, apiBaseUrl]);

  /*
   * SELECT UP TO THREE HOTELS WITH PHOTOS
   *
   * Begin by copying the hotels from the search result and then filter to only include those that have
   * a truthy image url that has not failed in the current search. Sort the resulting hotels by distance_m
   * in ascending order and limit to only three. This assumes that the hotel data and their distances are
   * in the expected format. If a hotel’s image fails to load, no replacement hotels will be found.
   */
  const hotels = [...(search?.hotels || [])].filter(place => place.image && !failedImages.has(place.image)).sort((a, b) => a.distance_m - b.distance_m).slice(0, 3);
  /*
   * FILTER THE SELECTED HOTELS
   *
   * Filter the three selected hotels by matching the name of the hotel (case-insensitively) against
   * a substring of the user’s filter text. Before matching, trim any whitespace from the filter text.
   * This is local filtering and does not require a request to the backend. Since this filtering occurs
   * after limiting to only three hotels, no other hotels will be revealed. This code assumes that the
   * hotel.name value is a string.
   */
  const visible = hotels.filter(hotel => hotel.name.toLowerCase().includes(filter.trim().toLowerCase()));

  /*
   * RESULTS SECTION AND HEADER
   *
   * Display a results section with an accessible label for the destination. Indicate that the results
   * display up to three nearby hotels with photos, sorted by distance. Display search radius options
   * of 1609, 5000, 16093 and 24140 meters (1 mile, 3.1 miles, 10 miles and 15 miles). Before updating
   * state, convert the currently selected radius to a number.
   */
  return <section className="hotel-results" aria-label={`Hotels near ${destination.name}`}>
    <div className="hotel-results__head">
      <div><span className="hotel-results__eyebrow">Stay close to the discovery</span><h3>Hotels near {destination.name}</h3><p>Up to three nearby hotels with photos, ordered by distance from this landmark.</p></div>
      <label className="hotel-results__radius">Search radius<select aria-label="Hotel search radius" value={radius} onChange={event => setRadius(Number(event.target.value))}>
        <option value={1609}>1 mile</option><option value={5000}>3.1 miles</option><option value={16093}>10 miles</option><option value={24140}>15 miles</option>
      </select></label>
    </div>
    {/*
     * FILTER CONTROL AND RESULT COUNT
     *
     * Display an accessible filter input to search by hotel name. Once loading is complete and the status
     * is ok, display the number of selected hotels with photos (using singular or plural count based on
     * the number). This is the count of hotels before filtering by name. Otherwise, display Nearby stays.
     */}
    <div className="hotel-results__tools"><label className="hotel-results__filter"><Search size={16}/><input aria-label="Filter hotel names" placeholder="Filter these hotels…" value={filter} onChange={event => setFilter(event.target.value)}/></label>
      <span>{!loading && search?.status === 'ok' ? `${hotels.length} nearby ${hotels.length === 1 ? 'hotel' : 'hotels'}` : 'Nearby stays'}</span>
    </div>
    {/*
     * LOADING, ERROR AND EMPTY STATES
     *
     * Use aria-live polite to update results and aria-busy when loading. While loading, display three
     * skeleton cards along with a loading message for screen readers. If the status is not ok, display
     * the provided message or a message with role alert. If no matching hotels remain after filtering,
     * distinguish between a mismatch based on the name filter and no hotels with loadable photos. In the
     * latter case, suggest that the user expand the search radius. This distinction is determined by
     * whether any hotels remain before filtering by name.
     */}
    {/*
     * HOTEL RESULT CARDS
     *
     * Display each hotel as an article with an id key. Include a HotelPhoto component and pass the
     * callback function to be called on failure. Convert distance_m to miles by dividing by 1609.344,
     * displaying two decimal places. Display the name and address (or Address not supplied if no address
     * is provided). Tell users to check availability and rates at the hotel. All text in hotel cards is
     * rendered as text by React (not injected as HTML).
     */}
    <div aria-live="polite" aria-busy={loading}>
      {loading ? <div className="hotel-results__grid">{[1,2,3].map(id => <div className="hotel-results__skeleton" key={id}/>)}<span className="hotel-results__sr-only">Automatically finding nearby hotels…</span></div>
      : search?.status !== 'ok' ? <div className="hotel-results__message"><Hotel size={26}/><p role="alert">{search?.message || 'Hotel search is unavailable.'}</p></div>
      : visible.length === 0 ? <div className="hotel-results__message"><MapPin size={26}/><p>{hotels.length ? 'No hotel names match your filter.' : 'No hotels with loadable photos found here. Try a larger search radius.'}</p></div>
      : <div className="hotel-results__grid">{visible.map(hotel => <article className="hotel-result-card" key={hotel.id}>
          <HotelPhoto hotel={hotel} onFailure={hideFailedImage}/>
          <div className="hotel-result-card__top"><span className="hotel-result-card__icon"><Hotel size={22}/></span><span>{(hotel.distance_m / 1609.344).toFixed(2)} miles away</span></div>
          <h4>{hotel.name}</h4><p>{hotel.address || 'Address not supplied'}</p>
          <small>Rates and availability: check with hotel</small>
          {/*
           * MAP AND WEBSITE LINKS
           *
           * For Google Maps, the intended search URL uses the hotel’s lat and lng with api=1. Although this
           * URL is labeled as Directions, it is intended to search for a location rather than a route that is
           * being calculated by this component or a link to a location with a landmark as the origin. For
           * website links, display a link if the url begins with the intended prefix of either HTTP or HTTPS.
           * External links will open in a new tab using noopener noreferrer. The Maps link uses a plain URL,
           * while the website link uses a valid JavaScript regular expression to check the prefix.
           */}
          <div className="hotel-result-card__links"><a target="_blank" rel="noopener noreferrer" href={`https://www.google.com/maps/search/?api=1&query=${hotel.latitude},${hotel.longitude}`}><MapPin size={13}/> Directions</a>
            {hotel.website && /^https?:\/\//.test(hotel.website) && <a href={hotel.website} target="_blank" rel="noopener noreferrer">Hotel website <ExternalLink size={12}/></a>}
          </div>
        </article>)}</div>}
    </div>
    {/*
     * PROVIDER ATTRIBUTION AND DISTANCE NOTE
     *
     * Include links to credit OpenStreetMap and Geoapify contributors. Both of these link’s href values
     * are plain HTTPS URLs. Indicate that distances are estimated as straight-line and that the hotels
     * found through the search may not necessarily indicate prices, availability or ratings.
     */}
    <p className="hotel-results__attribution"><a href="https://www.geoapify.com/" target="_blank" rel="noopener noreferrer">Powered by Geoapify</a> · <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">© OpenStreetMap contributors</a><br/>Distances are straight-line estimates. Search results do not confirm room availability, prices or ratings.</p>
  </section>;
}

