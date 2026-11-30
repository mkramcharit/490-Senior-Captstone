/*
 * AUTOMATIC AIRPORT LOOKUP
 * Use the point of interest’s coordinates to autoload an airport
 * In AirportResults, use the airport provided by the backend near the point of interest
 * The user can either only see international airports or see all airports
 * This component will look up an airport once valid destination coordinates are available
 * Changing the airport filter will initiate a new lookup (there is no search button)
 * The backend will select which airport to show and how far away it is
 * This component is responsible for retrieving and displaying this information
 */

/*
 * IMPORTS
 * This component uses React.
 * useState is used to store component state
 * useEffect is used to make requests, handle retries, and clean up when any dependencies change
 * MapPin, Plane, and ExternalLink are imported from lucide-react into this component
 * Using useState will store data between renders and cause a re-render when updated
 * Using imported icons will create SVGs – they do not make requests or perform searches
 */
import React, { useEffect, useState } from 'react';
import { Plane, MapPin, ExternalLink } from 'lucide-react';

/*
 * EMBEDDED STYLES
 * A constant called AIRPORT_STYLES uses a template literal to create embedded CSS specific to this
 * component
 * The following styles are defined: a results card, a header, a select field that shows which
 * airport was chosen, a loading indicator, the name and codes of the airport, links and notes
 * about the data displayed
 * Media queries match screens up to 680px wide
 * If reduced motion is requested, the loading indicator will be made non-animated to remove any
 * movement
 * Using the airport-results class prefix ensures these styles only target this component
 * Using flex boxes to style the header, body, and distance fields
 * On screens smaller than or equal to 680px, the header will stack and the body will wrap
 * Using the prefers-reduced-motion query will hide the animated SVG but still show the text
 * As this uses a constant defined outside of this component’s function, it will not be recreated
 * each time the component is rendered
 */
const AIRPORT_STYLES = `
.airport-results{margin:24px 0;padding:28px;border:1px solid rgba(255,255,255,.13);border-radius:24px;background:linear-gradient(130deg,rgba(44,65,89,.45),rgba(20,23,35,.75));color:#f5f7fc}
.airport-results__head{display:flex;justify-content:space-between;align-items:flex-start;gap:20px}
.airport-results__eyebrow{font-size:11px;letter-spacing:.14em;text-transform:uppercase;color:#94cff4;font-weight:700}
.airport-results h3{margin:8px 0;font-size:26px;line-height:1.2}
.airport-results p{color:#b9c6d9;font-size:14px;line-height:1.6;margin:8px 0}
.airport-results__select{display:grid;gap:7px;color:#bac8da;font-size:12px;flex-shrink:0}
.airport-results select{padding:10px 12px;border-radius:12px;border:1px solid #46536a;background:#172436;color:white;font:inherit;max-width:100%}
.airport-results__body{display:flex;gap:20px;align-items:center;margin-top:22px}
.airport-results__icon{display:grid;place-items:center;width:64px;height:64px;flex-shrink:0;background:#233e55;border:1px solid #3c6079;border-radius:18px;color:#a7d9fa}
.airport-results h4{font-size:23px;line-height:1.3;margin:0 0 6px;overflow-wrap:anywhere}
.airport-results__code{display:inline-block;font-size:13px;letter-spacing:.06em;padding:4px 8px;margin-left:9px;border-radius:7px;background:#29485f;color:#bfe5ff;vertical-align:middle}
.airport-results__distance{margin-left:auto;text-align:right;flex-shrink:0}
.airport-results__distance strong{display:block;font-size:28px;line-height:1.4;color:#f5f7fc}
.airport-results__distance span{font-size:12px;color:#afc2d8}
.airport-results__links{display:flex;flex-wrap:wrap;gap:18px;margin-top:18px}
.airport-results a{display:inline-flex;align-items:center;gap:6px;color:#a7d9fa;font-size:13px;text-decoration:underline;text-underline-offset:3px}
.airport-results a:hover{color:white}
.airport-results__note{font-size:12px!important;margin-top:18px!important}
.airport-results__loading{display:flex;align-items:center;gap:12px;margin:24px 0;color:#c1d7ea}
.airport-results__loading svg{animation:airport-pulse 1.4s ease-in-out infinite}
@keyframes airport-pulse{50%{opacity:.35;transform:translateX(5px)}}
@media(prefers-reduced-motion:reduce){.airport-results__loading svg{animation:none}}
@media(max-width:680px){.airport-results{padding:20px}.airport-results__head{flex-direction:column}.airport-results__body{flex-wrap:wrap}.airport-results__body>div:nth-child(2){flex:1;min-width:180px}.airport-results__distance{margin-left:0;text-align:left}.airport-results h3{font-size:23px}}
`;

/*
 * COMPONENT INPUTS
 * This component receives a destination and apiBaseUrl from the parent component
 * Use destination’s name in the header and accessible information
 * Use destination.lng as the longitude
 * Use destination.lat as the latitude
 * This component must receive a destination
 */
export default function AirportResults({ destination, apiBaseUrl }) {
  /*
   * LOCAL STATE
   * internationalOnly is used to determine which airports to retrieve. Initially set to false.
   * result will be either an airport returned from the backend or an error object
   * loading is used to show the loading indicator. Initially set to true
   * retry is used to store how many automatic retries have been performed. Initially set to 0
   * Initially result is set to null because no data has been returned yet. If successful, result
   * will have an airport property. If there is no-coordinates or an error, result will have a status
   * and message property. retry is used as a dependency in the effect (but is not displayed on the
   * screen). Unless the component is remounted, internationalOnly will continue to be set as it
   * initially was when destination changes
   */
  const [internationalOnly, setInternationalOnly] = useState(false);
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);
  const lat = destination.lat;
  const lon = destination.lng;
  /*
   * VALIDATE COORDINATES
   * Both coordinates must not be empty strings and both must be required
   * Both coordinates will be converted using Number() and must be finite
   * The absolute value of the latitude must be less than or equal to 90
   * The absolute value of the longitude must be less than or equal to 180
   * This does not alter either lat or lon
   * This is where the coordinates are converted into numbers to ensure only strings or numbers can
   * be converted to numbers (validated in the backend)
   * Using explicit checks for empty strings, null, or undefined allows 0 to be a valid coordinate
   * because Number.isFinite() will reject NaN and infinite values. While accepting (as this can
   * convert booleans or only whitespaces into numbers), this does not strictly ensure that the value
   * is either a number or a string that can be converted to a number. Ultimately, the original
   * values will still be used in the URL and it is up to the backend to ensure the request is valid
   */
  const valid = lat !== null && lat !== undefined && lat !== '' &&
    lon !== null && lon !== undefined && lon !== '' &&
    Number.isFinite(Number(lat)) && Number.isFinite(Number(lon)) &&
    Math.abs(Number(lat)) <= 90 && Math.abs(Number(lon)) <= 180;

  /*
   * RESET RETRY COUNT
   * When internationalOnly changes, if either lat or lon changes, reset retry to 0 so that every new
   * destination or search can have its own retry count
   * Changing apiBaseUrl will cause a new request but will not reset retry within this effect
   *
   * This effect will run on initial load and every time any of the listed dependencies change
   */
  useEffect(() => setRetry(0), [lat, lon, internationalOnly]);

  /*
   * REQUEST EFFECT DEPENDENCIES
   * If any of these change: valid, apiBaseUrl, lat, lon, internationalOnly, or retry, the request
   * effect will be executed again
   * Each effect will clean up the last request before executing the new request
   * Increasing retry intentionally starts a new request even when the coordinates don’t change.
   * Valid is determined based on the current coordinates. When dependencies change, React will first
   * run the cleanup before running the new effect. In development, React Strict Mode may also run
   * setup and cleanup more than once
   */
  useEffect(() => {
    /*
     * HANDLE MISSING COORDINATES
     * If the coordinates are not valid, stop attempting to load – instead show a note about
     * missing_coordinates rather than attempting to load an airport
     *
     * This early return prevents creating a URL or making a fetch request with invalid coordinates
     * This branch will provide user-facing information instead of throwing an error. Any previously
     * valid request will be cancelled by the cleanup in the earlier effect
     */
    if (!valid) {
      setLoading(false);
      setResult({ status: 'missing_coordinates', message: 'This landmark needs coordinates before its closest airport can be found.' });
      return;
    }
    /*
     * REQUEST CANCELLATION
     * Each valid request will have its own AbortController created
     * When the request effect is cleaned up (whether due to dependencies changing or the component
     * unmounting), the request will be cancelled
     * Before setting the result, error or loading state of a request, its signal will first be checked
     * to avoid cancelling a request overwriting a newer search
     * The controller’s signal is passed into fetch and used to protect asynchronous handlers. While
     * cancelling a request in a browser will not necessarily stop work already initiated by the
     * backend, the initial calls to setLoading and setResult are not protected by the signal check –
     * only the later asynchronous updates are
     */
    const controller = new AbortController();
    /*
     * START A NEW SEARCH
     * Set loading to true and remove the old result
     * Use URLSearchParams to encode international_only as either true or false (depending on whether
     * internationalOnly is false or true) as a string, lat, and lon
     * Use the provided apiBaseUrl to make a GET request to /api/airports
     * This request will not include a Geoapify API key
     * Clearing result will remove the old airport while loading a new lookup
     * URLSearchParams turns the values into encoded items in a query string. This request uses GET
     * without any explicit credentials, headers, or body. The default fetch credentials are used.
     * apiBaseUrl should be configured as the parent application expects
     */
    setLoading(true);
    setResult(null);
    const params = new URLSearchParams({ lat, lon, international_only: String(internationalOnly) });
    fetch(`${apiBaseUrl}/api/airports?${params}`, { signal: controller.signal })
      /*
       * PARSE THE HTTP RESPONSE
       * Attempt to parse the response as JSON; if it fails, use null
       * If the request was not successful, use the provided detail message (if any) or the default
       * airport-search message
       * Any HTTP status code of 500 or higher will be marked as retryable
       * This does not automatically mark 4xx status codes as retryable
       * As fetch typically resolves on HTTP error status codes, response.ok must explicitly be checked.
       * response.ok covers a successful 200-299 status. A string detail is used directly unless there is
       * an object or array detail in which case the default message will be used. Before being thrown
       * into the promise chain, an Error object will have a custom retryable property
       */
      .then(async response => {
        const data = await response.json().catch(() => null);
        if (!response.ok) {
          const error = new Error(typeof data?.detail === 'string' ? data.detail : 'Airport search could not finish.');
          error.retryable = response.status >= 500;
          throw error;
        }
        /*
         * PROVIDER STATUS RESPONSES
         * Even when the HTTP status is successful, a non-ok status response will be treated as Unexpected
         * airport response
         * This does not include the message from the response specific to the provider
         * This is not automatically marked as retryable
         *
         * Optional chaining safely checks data when parsing JSON results returns null. Using Object.hasOwn
         * requires that airport be an own property of the response object. While a successful HTTP status
         * is necessary, there must also be the expected application-level status and field to be
         * considered successful. Throwing here sends the request to the shared catch handler
         */
        if (data?.status !== 'ok' || !Object.hasOwn(data, 'airport')) throw new Error('Unexpected airport response.');
        /*
         * VALIDATE RESPONSE STRUCTURE
         * The response must have an airport property and its status must be equal to ok
         * A null airport value is allowed because this means that an airport was looked up but none were
         * found
         * If there is an airport value, its name must be truthy and its distance_m must be finite
         * This does not validate any airport object values except the distance (its coordinates or that
         * the distance is not negative)
         * Number.isFinite checks distance_m without converting it, meaning a string that could be
         * converted would still be rejected. Additionally, truthy airport values must also be truthy in
         * their name. Neither the sign, address, distance, nor longitude/latitude are checked by this
         * expression. Because of the truthiness check, both null and other falsey airport values will not
         * have these validations performed – though this does not strictly require the airport to be an
         * object or null
         */
        if (data.airport && (!data.airport.name || !Number.isFinite(data.airport.distance_m))) throw new Error('Incomplete airport response.');
        return data;
      })
      /*
       * STORE RESULTS AND HANDLE ERRORS
       * Only store results if the request is not cancelled
       * For handled errors, an error message will be provided and the status will be set to error
       * Any TypeError will be considered retryable and the cannot-reach-service message will be
       * displayed
       * Many TypeErrors are due to connection issues, but not all TypeErrors are connection issues
       * The retryable status for HTTP server errors will be maintained
       * Once the active request has been completed, set loading to false
       *
       * The first then handler will return data that is passed to the next success handler
       * Rejected fetch requests and thrown validation errors will be caught by catch. Before updating a
       * request’s loading, error or result status, its signal will first be checked in order to avoid
       * overwriting the state of a newer request. Finally will run after success or failure, though only
       * the active request can clear loading. Cleanup returns a function and is not immediately aborted
       * during effect setup
       */
      .then(data => { if (!controller.signal.aborted) setResult(data); })
      .catch(error => {
        if (!controller.signal.aborted) setResult({ status: 'error', retryable: error instanceof TypeError || error.retryable,
          message: error instanceof TypeError ? 'Cannot reach the airport service. Check that the backend is running.' : error.message });
      })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [lat, lon, internationalOnly, retry, valid, apiBaseUrl]);

  /*
   * AUTOMATIC RETRIES
   * A new request will only be attempted after loading is complete, if the current error is
   * retryable and fewer than two retrials have been performed
   * If the first request fails, wait two seconds before attempting to run it. If the second request
   * fails, wait four seconds before attempting to run it.
   * Increasing retry will cause the request effect to run
   * When the retry effect is cleaned up, the timeout will be cleared
   * This creates one attempt and up to two retries for a stable user experience
   * There is no button to manually retry in this component
   *
   * The guard prevents retrying while loading, after a non-retryable result, and once two retries
   * have been attempted. The delay is 2000 multiplied by retry plus 1 milliseconds: two seconds with
   * retry 0 and four seconds with retry 1. Using the functional update state will use the most
   * recent retry value. Using clearTimeout prevents an outdated pending retry from firing when
   * either a dependency or unmount occurs. These delays will occur after the failed request has
   * finished (not after it began)
   */
  useEffect(() => {
    if (loading || !result?.retryable || retry >= 2) return;
    const timer = setTimeout(() => setRetry(count => count + 1), 2000 * (retry + 1));
    return () => clearTimeout(timer);
  }, [loading, result, retry]);

  /*
   * CURRENT AIRPORT
   * Use the airport from result if available
   * If there is an error or an airport is currently being loaded, there will be no airport (either
   * because the result has been removed or it has been replaced with an error object)
   * Using optional chaining will return undefined if result is null or does not have an airport
   * property. Because this derived value is recalculated on every render rather than being stored
   * separately, when rendering during a transition it will first check loading – meaning the loading
   * content will take precedence over the airport content
   */
  const airport = result?.airport;
  /*
   * GOOGLE MAPS DIRECTIONS LINK
   * The desired directions URL uses Google’s maps directions format with api=1
   * origin should be the latitude and longitude of the point of interest
   * destination should be the latitude and longitude of the airport
   * This link will be used to go externally (not to create a route or use a Google Maps API key)
   * The Markdown formatting used when pasting has been converted back to a standard directions URL
   * used in JSX
   *
   * The ternary will not check an airport’s coordinates when there is no airport. This link will use
   * the current destination as the origin and the coordinates returned as the destination. Only when
   * the user clicks on the directions anchor will this link be followed. This component does not
   * retrieve any Google routing information, specify a travel mode, or determine a travel time
   */
  const directions = airport ? `https://www.google.com/maps/dir/?api=1&origin=${lat},${lon}&destination=${airport.latitude},${airport.longitude}` : '';
  /*
   * ACCESSIBLE RESULTS SECTION
   * A section will be created displaying the name of the provided destination
   * A style tag will be added to the section using AIRPORT_STYLES
   * Where this section will be placed within Trip Canvas is determined by the parent component
   *
   * Using an accessible label, the results region is associated with the destination name. Using a
   * normal style element, a constant string is inserted into the CSS. Because all React hooks are
   * called before returning JSX, consistent ordering will be maintained whether showing loading,
   * error or success content
   */
  return <section className="airport-results" aria-label={`Closest airport to ${destination.name}`}>
    <style>{AIRPORT_STYLES}</style>
    {/*
     * HEADER AND AIRPORT SELECTOR
     * The header will show either closest international airport or closest airport
     * A note will be provided that explains that the airport lookup uses the point of interest’s
     * location
     * A select field will be linked to a string version of internationalOnly
     * Switching this option will convert the string of true into a boolean
     * Switching this option will cause a new request to be made
     * Using the provided text label, it will be explained what type of airport the provider returned
     * (this does not mean that it is the closest passenger airport that could be found worldwide)
     *
     * The select field is controlled – the shown value will always come from component state. Because
     * HTML option values are strings, a change handler will compare against the literal string of true
     * in order to create a boolean. Using a label around the select associates the visible Airport
     * type with the control. Changing state will result in a re-render and changing the dependencies
     * will cause the request effect to run
     */}
    <div className="airport-results__head">
      <div><span className="airport-results__eyebrow">Getting there</span>
        <h3>{internationalOnly ? 'Closest international airport' : 'Closest airport'} to {destination.name}</h3>
        <p>Automatically found using this landmark’s location.</p>
      </div>
      <label className="airport-results__select">Airport type
        <select value={String(internationalOnly)} onChange={event => setInternationalOnly(event.target.value === 'true')}>
          <option value="false">All airports</option><option value="true">International airports only</option>
        </select>
      </label>
    </div>
    {/*
     * LOADING AND EMPTY STATES
     * Using aria-live=polite, new content will be announced while using aria-busy to indicate loading
     * A loading indicator displaying a plane and loading text will be shown during a request
     * If there is no airport available, either a result message or a fallback message will be shown
     * If the stored status is error, then role=alert will be used
     * The nested conditional will display either a loading state, no-airport feedback, or airport
     * details – only one of these three branches will be shown. The fragment groups successful-result
     * elements without creating an additional wrapping element. Neither a missing-coordinates nor a
     * missing-results message will have role=alert unless a stored error is present
     * Using aria-live, assistive technologies will be able to access updates without changing keyboard
     * focus
     */}
    <div aria-live="polite" aria-busy={loading}>
      {loading ? <div className="airport-results__loading"><Plane size={24}/><span>Finding the closest airport…</span></div>
        : !airport ? <p role={result?.status === 'error' ? 'alert' : undefined}>{result?.message || 'No airport was returned for this location.'}</p>
        : <>
          <div className="airport-results__body">
            <div className="airport-results__icon"><Plane size={30}/></div>
            {/*
             * AIRPORT NAME AND IDENTIFIERS
             * Use english_name as the airport name unless that is not available and in that case use name
             * If available, show the IATA code as a badge
             * If the english_name is not equal to the airport’s name, then below the displayed english_name
             * show the airport’s name. If both an ICAO code and address are also available, display them
             * All of these will be displayed as text in React (not as HTML)
             *
             * Using a logical-OR, use english_name only when it is truthy. Only show a paragraph with an
             * alternate name if both there is an English name and the original name is different. Both IATA
             * and ICAO are optional identifiers and do not verify that the airport is passenger accessible.
             * React will escape string content that is displayed using these expressions. Always show an
             * address paragraph – if no content is provided it will be blank
             */}
            <div><h4>{airport.english_name || airport.name}{airport.iata && <span className="airport-results__code">{airport.iata}</span>}</h4>
              {airport.english_name && airport.english_name !== airport.name && <p>{airport.name}</p>}
              <p>{airport.address}</p>
              {airport.icao && <p>ICAO: {airport.icao}</p>}
            </div>
            {/*
             * DISTANCE DISPLAY
             * Convert distance_m into miles by dividing by 1609.344 and display with one decimal place
             * Label the distance as the straight-line distance from the point of interest
             * This distance is from the backend’s estimated result (using location and facility data) – it is
             * not from the Google Maps directions URL
             * Dividing by 1609.344 converts meters into statute miles. toFixed(1) creates a displayed string
             * with one digit after the decimal point. This is only for formatting – the original value will
             * not be altered. This does not represent ticket availability, terminal access distance, flight
             * time, or road distance
             */}
            <div className="airport-results__distance"><strong>{(airport.distance_m / 1609.344).toFixed(1)} miles</strong><span>from the landmark · straight-line</span></div>
          </div>
          {/*
           * DIRECTIONS AND WEBSITE LINKS
           * Open a new tab (target=_blank) with rel=noopener noreferrer when navigating to directions.
           * If a website is provided and passes the intended validation for either HTTP or HTTPS prefix, provide a link to the airport’s website.
           * The regular expression used when pasting Markdown has been reverted to checking for an HTTP or HTTPS prefix.
           * This does not validate the content of the website. Additional URL validation will take place on the airport service backend.
           *
           * The website condition uses a case-sensitive regular expression anchored at the beginning
           * of the string. It accepts lowercase http:// or https:// prefixes and does not constitute
           * full URL validation. noopener prevents the opened page from accessing this page through
           * window.opener; noreferrer suppresses referrer information for that navigation. MapPin
           * and ExternalLink are visual indicators beside their respective links.
           */}
          <div className="airport-results__links">
            <a href={directions} target="_blank" rel="noopener noreferrer"><MapPin size={15}/> Directions from landmark</a>
            {airport.website && /^https?:\/\//.test(airport.website) && <a href={airport.website} target="_blank" rel="noopener noreferrer">Airport website <ExternalLink size={14}/></a>}
          </div>
          {/*
           * AIRPORT SERVICE NOTE
           * The provided location is for a mapped airport facility (not a terminal or road).
           * The all-airports option may include small or private airports, so ensure passenger service is confirmed before planning to fly.
           *
           * This explanatory note is part of the successful-airport branch. It helps distinguish the
           * provider's mapped facility result from a verified commercial departure airport. The note
           * does not change the search filter or perform an additional passenger-service check.
           */}
          <p className="airport-results__note">Distance uses the mapped airport location, not a terminal or road route. All airports can include small or private airfields; confirm passenger service before planning flights.</p>
        </>}
    </div>
    {/*
     * PROVIDER ATTRIBUTION
     * Provide links to thank Geoapify and OpenStreetMap contributors.
     * These links will open in a new tab with noopener noreferrer.
     * The Markdown attribution links used when pasting have been reverted to plain HTTPS links in JSX.
     *
     * Attribution appears outside the loading and result branches, so it stays visible while
     * requests are running or when no airport is available. These anchors identify the data
     * providers rather than triggering another airport search.
     */}
    <p className="airport-results__note"><a href="https://www.geoapify.com/" target="_blank" rel="noopener noreferrer">Powered by Geoapify</a> · <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">© OpenStreetMap contributors</a></p>
  </section>;
}
/*
 * SCOPE OF THIS FILE
 * This component will display information about and provide links to external websites.
 * The backend provides airport information, distance calculation, access to Geoapify, and caching on the server side.
 * These comments describe this component and do not alter its code.
 *
 * The frontend does not store the provider API key, query PostgreSQL directly, or maintain
 * a reusable airport-result cache in this file. Component state lasts for the mounted
 * component instance. Restarting or unmounting that instance resets its local state.
 * Backend caching, provider rules, and distance accuracy depend on the separate airport
 * service implementation.
 */
