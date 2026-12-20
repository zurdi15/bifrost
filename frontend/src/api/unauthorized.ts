/** Dispatched on window when the hub answers 401 to a non-auth call: the
 * control store hears it and re-checks who we are. Its own module so tests
 * that mock the API client don't have to mock this too. */
export const UNAUTHORIZED_EVENT = 'bf:unauthorized';
