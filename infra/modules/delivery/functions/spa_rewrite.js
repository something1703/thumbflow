// Viewer-request, default behaviour only (architecture §12): SPA routing without custom error responses.
// A path whose last segment has no dot is an app route -> /index.html. Files (assets/x.js, config.json) pass.
// /t/*, /api/* and /runs/* have their own behaviours and never reach this function; the guard below keeps
// them untouched even if a behaviour is ever removed, so a missing thumbnail stays a real 403/404.
function handler(event) {
  var request = event.request;
  var uri = request.uri;

  if (uri === '/t' || uri.indexOf('/t/') === 0 ||
      uri === '/api' || uri.indexOf('/api/') === 0 ||
      uri === '/runs' || uri.indexOf('/runs/') === 0) {
    return request;
  }

  var last = uri.substring(uri.lastIndexOf('/') + 1);
  if (last.indexOf('.') === -1) {
    request.uri = '/index.html';
  }
  return request;
}
