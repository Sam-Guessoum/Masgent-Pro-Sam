/** Same-origin JSON client for the Masgent server. POSTs carry the CSRF header the server requires. */
export async function api(path, body) {
  const response = await fetch('./api' + path, body === undefined ? {} : {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Masgent-Request': '1' },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const details = await response.json().catch(() => ({}));
    const error = new Error(details.error || messageFor(response.status));
    error.status = response.status;
    error.prompt = details.prompt;
    throw error;
  }
  return response.json();
}

function messageFor(status) {
  if (status === 401) return 'Your session has ended. Sign in again.';
  if (status === 403) return 'The server refused this request.';
  if (status === 404) return 'That item no longer exists.';
  if (status === 409) return 'That action is not possible right now.';
  if (status === 413) return 'The file is too large.';
  if (status === 429) return 'Too many requests. Wait a moment and try again.';
  if (status >= 500) return 'The server could not complete the request. Try again shortly.';
  return `Request failed (${status}).`;
}

export const MAX_UPLOAD = 10 * 1024 * 1024;

export function encodeFile(file) {
  if (file.size > MAX_UPLOAD) return Promise.reject(new Error(`${file.name} is larger than 10 MB.`));
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',')[1]);
    reader.onerror = () => reject(new Error('Could not read ' + file.name + '.'));
    reader.readAsDataURL(file);
  });
}

export const encodePath = name => name.split('/').map(encodeURIComponent).join('/');
