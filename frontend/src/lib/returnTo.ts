/**
 * The page asked for before signing in, for the links of the alerts.
 * Kept in the tab, never read from the address: a link cannot send someone
 * to another site after they signed in.
 */
const KEY = "return_to";

export function rememberPage(): void {
  const page = window.location.pathname + window.location.search;
  if (page.startsWith("/dashboard/")) sessionStorage.setItem(KEY, page);
}

/** Once: the next sign-in goes to the home page. */
export function takeRememberedPage(): string | null {
  const page = sessionStorage.getItem(KEY);
  sessionStorage.removeItem(KEY);
  return page?.startsWith("/dashboard/") ? page : null;
}
