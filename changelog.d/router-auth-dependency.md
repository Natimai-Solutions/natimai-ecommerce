### Changed

- API: the routes `BaseRouter` generates (and the routes of its subclasses
  that check the router's policy: products, categories, orders, places,
  shipping routes) refuse a caller their policy does not let in before
  validating the request. An anonymous caller or a customer sending an
  invalid body or parameter now gets the refusal (403
  `resource.authentication_required`, `resource.superuser_required`,
  `auth.role.forbidden`…, unchanged), no longer the 422 of the body. Only a
  body that is not JSON at all is still refused first (422).
- Back end: the policy check moves from the endpoint bodies
  (`BaseRouter._check_auth`, removed) into a dependency,
  `BaseRouter.caller(action)`, giving the route its caller once let in.
