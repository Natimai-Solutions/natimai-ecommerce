### Fixed

- Moving from one item to another on the same page no longer shows the
  previous one while the next loads:
  - catalogue: picking another category left the previous one's products,
    spec filters, manufacturers and counts under the new title for one or
    two requests;
  - product page: breadcrumb, tab title and wishlist heart of the previous
    product;
  - advice (`/conseils`): another type or page showed the previous list;
  - checkout: another address kept the previous one's delivery modes and
    amounts;
  - back office: messaging (previous conversation, also after an action
    answered late), grouped departures (previous departure's orders), AI
    review (previous draft), product form (previous product's
    characteristics).
