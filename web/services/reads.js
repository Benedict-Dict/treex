// Cache only immutable index and comparison pages. A failed request must be
// retriable, even if a newer request for the same key is already cached.
export function recentReads(limit) {
  const values = new Map();
  return {
    get(key, fetch) {
      let request = values.get(key);
      if (request) {
        values.delete(key);
      } else {
        request = fetch().catch(error => {
          if (values.get(key) === request) values.delete(key);
          throw error;
        });
      }
      values.set(key, request);
      if (values.size > limit) values.delete(values.keys().next().value);
      return request;
    },
    clear() { values.clear(); },
  };
}
