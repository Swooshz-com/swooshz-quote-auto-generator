// What the app's answer to a read or a delete says, for everyone who asks: a live feature run's guard, clean-up, AI
// ledger and steps, and the walk of live's quotes (scripts/rehearsal-check.mjs). Clean-up never looks again for an item that
// is gone, and the walk goes on without it, so only the app's own words say that.

export const jsonOf = async (response) => response.json().catch(() => null);

// The app says exactly this of what is not there. What stands in front of it may answer 404 in plain text or JSON of its own.
export const saysGone = async (response) => response.status() === 404 && (await jsonOf(response))?.error === "Not found";

// The app's answer to a delete it did, whatever the kind of item. A sign-in page in front of it may answer 200 too.
export const saysDeleted = (status, body) => status === 200 && body?.status === "deleted";

// An answer that is a fault of the app, in the words of the run's result, or nothing. The page's requests and the run's own
// are both told by it.
export const faultOf = (status) => (status >= 500 ? `the server answered ${status}` : null);

// What a read gave. item: the part that holds what was asked for, where that may be gone: null then says that it is. Any
// other answer is an error, also a 200 without that part.
export async function answerOf(response, item = null) {
  if (item && await saysGone(response)) return null;
  const status = response.status();
  const body = status === 200 ? await jsonOf(response) : null;
  if (!body || (item && !body[item])) throw new Error(`the app answered ${status}${body ? ` without ${item}` : ""} to a read the run needs`);
  return body;
}
