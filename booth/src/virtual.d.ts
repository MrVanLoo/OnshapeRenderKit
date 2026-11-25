declare module 'virtual:booth-hdri' {
  /**
   * HDRIs embedded at build time from assets-cache/booth/, keyed by manifest asset id. `format` is
   * "ultrahdr" (re-encoded by scripts/ultrahdr.ts, the default) or "hdr" (BOOTH_HDRI_FORMAT=hdr).
   */
  export const HDRI_ASSETS: Readonly<Record<string, { readonly format: string; readonly base64: string } | undefined>>;
}

declare module 'virtual:booth-wood' {
  /**
   * Wood maps embedded at build time from the texture zips in assets-cache/booth/, keyed by
   * manifest asset id: base64 JPEGs (scripts/wood-plugin.ts). Empty when none were fetched.
   */
  export const WOOD_MAPS: Readonly<Record<string, { readonly color?: string; readonly roughness?: string; readonly normal?: string } | undefined>>;
}

/** package.json version, injected by vite.config.ts. */
declare const __BOOTH_VERSION__: string;
