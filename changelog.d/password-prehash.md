### Security

- Passwords: every byte of a password counts. bcrypt reads the first 72 bytes
  only, so two passwords sharing them were the same password; a password is
  now reduced to a keyed digest (HMAC-SHA-256 with the hash's salt) before
  bcrypt. An existing hash still verifies as before and is replaced at the
  account's next successful login: nobody has to reset their password.
