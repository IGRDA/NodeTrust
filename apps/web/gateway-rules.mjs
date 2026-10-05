export const apiGatewayPrefix = "/api/v1";

export function rewriteApiGatewayPath(requestUrl) {
  return `${requestUrl.pathname.slice(apiGatewayPrefix.length) || "/"}${requestUrl.search}`;
}
