declare module 'virtual:booth-hdri' {
  /** HDRIs embedded at build time from assets-cache/booth/, keyed by manifest asset id. */
  export const HDRI_ASSETS: Readonly<Record<string, { readonly format: string; readonly base64: string } | undefined>>;
}

/** package.json version, injected by vite.config.ts. */
declare const __BOOTH_VERSION__: string;
