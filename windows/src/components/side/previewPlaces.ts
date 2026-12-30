/** Addresses and sites of Preview, as `PreviewOrigin` and `PreviewCookieOriginSync` read them on the Mac. */

const bare = (host: string): string => host.trim().toLowerCase().replace(/^\[(.*)\]$/, "$1").replace(/\.+$/, "");

export function isLoopback(host: string): boolean {
  const name = bare(host);
  return name === "localhost" || name === "::1" || /^127(\.\d{1,3}){3}$/.test(name);
}

/** The exact site: `https://` anywhere, or `http://` on this computer. Nothing with a path, a name or a wildcard. */
export function normalOrigin(raw: string): string | null {
  const text = raw.trim();
  if (!/^https?:\/\/[^\s*\\@?#%/]+\/?$/i.test(text) || /\p{Cc}/u.test(text)) return null;
  try {
    const url = new URL(text);
    if (!url.hostname || url.port === "0" || /:0+$/.test(text.replace(/\/$/, ""))) return null;
    return url.protocol === "https:" || isLoopback(url.hostname) ? url.origin : null;
  } catch {
    return null;
  }
}

export function originOf(address: string | null | undefined): string | null {
  if (!address) return null;
  try {
    const url = new URL(address);
    return url.username || url.password ? null : normalOrigin(url.origin);
  } catch {
    return null;
  }
}

/** The port of an address on this computer. */
export function localPort(address: string | null | undefined): number | null {
  const origin = originOf(address);
  if (!origin) return null;
  const { hostname, port, protocol } = new URL(origin);
  return isLoopback(hostname) && protocol === "http:" ? Number(port || 80) : null;
}

/** Where a cookie belongs. Its name and its value never get here. */
export interface CookieSite {
  domain: string;
  secure: boolean;
}

/** The sites that somebody signed in to, as far as the kept cookies tell. */
export function signedInSites(cookies: CookieSite[], ports: number[], known: string[]): string[] {
  const found = new Set<string>();
  for (const { domain, secure } of cookies) {
    const host = bare(domain).replace(/^\.+/, "");
    if (!host || /[*/\\\p{Cc}]/u.test(host)) continue;
    const written = host.includes(":") ? `[${host}]` : host;
    if (isLoopback(host)) {
      for (const port of ports) {
        const origin = normalOrigin(`${secure ? "https" : "http"}://${written}:${port}`);
        if (origin) found.add(origin);
      }
      for (const origin of known) if (bare(new URL(origin).hostname) === host) found.add(origin);
    } else {
      const own = normalOrigin(`https://${written}`);
      if (own) found.add(own);
      for (const origin of known) {
        const name = bare(new URL(origin).hostname);
        if (name === host || name.endsWith(`.${host}`)) found.add(origin);
      }
    }
  }
  return [...found].sort();
}
