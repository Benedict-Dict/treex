export const MIB = 1024 ** 2;
export const COMPUTER_ROOT = "::computer::";

export function unavailable(node) {
  return node.error != null || node.skip_reason != null;
}

// A missing comparison cell is different from an object of unknown size.
export function sizeLabel(bytes, partial, { t, formatBytes }) {
  if (bytes == null) return t("unknownSize");
  const size = formatBytes(bytes);
  return partial ? t("partialSize", { size }) : size;
}

export function nodeSize(node, tools) {
  return sizeLabel(unavailable(node) ? null : node.size_total, node.partial, tools);
}

export function signedValue(delta, format) {
  if (delta == null) return "—";
  return (delta > 0 ? "+" : delta < 0 ? "−" : "") + format(Math.abs(delta));
}

export function createFormatters(getLocale, getBase) {
  const t = (key, values) => getLocale().text(key, values);

  function formatBytes(bytes) {
    if (bytes === null || bytes === undefined) return "—";
    const sizeBase = getBase();
    let value = bytes;
    const units = getLocale().units[sizeBase];
    let unit = 0;
    while (value >= sizeBase && unit < units.length - 1) {
      value /= sizeBase;
      unit += 1;
    }
    return getLocale().size.format(value) + " " + units[unit];
  }

  function measuredSize(bytes, partial = false) {
    return sizeLabel(bytes, partial, { t, formatBytes });
  }

  function formatDetailSize(node, key, exactSize = false) {
    if (unavailable(node)) return t("unknownSize");
    const bytes = node[key];
    const label = bytes == null && key !== "size_total" ? "—" : measuredSize(bytes, node.partial);
    if (!exactSize) return label;
    const exact = node[`${key}_exact`];
    if (exact === undefined && !Number.isSafeInteger(bytes)) return label;
    const count = getLocale().count.format(exact === undefined ? bytes : BigInt(exact));
    return `${label} (${count}\u00a0${getLocale().units[getBase()][0]})`;
  }

  function formatDate(seconds) {
    return seconds == null || !Number.isFinite(seconds) || Math.abs(seconds) > 8.64e12
      ? "—" : getLocale().date.format(seconds * 1000);
  }

  return { t, formatBytes, measuredSize, formatDetailSize, formatDate,
    formatCount: value => getLocale().count.format(value) };
}
