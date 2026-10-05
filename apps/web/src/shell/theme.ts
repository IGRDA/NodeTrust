/** Resolve CSS tokens for canvas renderers such as Cytoscape. */
export function readTokens<const K extends readonly string[]>(
  names: K,
): Record<K[number], string> {
  const style = getComputedStyle(document.documentElement);
  return Object.fromEntries(
    names.map((name) => [name, style.getPropertyValue(`--${name}`).trim()]),
  ) as Record<K[number], string>;
}
