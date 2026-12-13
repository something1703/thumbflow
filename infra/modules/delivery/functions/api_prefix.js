// Viewer-request on /api/* only: the HTTP API routes are /v1/... on the $default stage (architecture §11),
// CloudFront serves them under /api (same origin as the UI, no CORS). Strip the prefix before the origin call.
function handler(event) {
  var request = event.request;
  var uri = request.uri.substring(4);
  request.uri = uri === '' ? '/' : uri;
  return request;
}
