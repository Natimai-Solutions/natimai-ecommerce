### Fixed

- Back office: a team member refused because of their role now gets
  `auth.role.forbidden` ("Your role does not give access to this action.")
  instead of `auth.superuser.required` ("Administrator access required."),
  which the superuser-only routes and anyone outside the team still get.
- Back office: every role that reads orders may list the grouped departures
  (the orders screen filters on them); customer service got a 403 when
  opening the orders. The costs stay hidden from everyone but administrators.
