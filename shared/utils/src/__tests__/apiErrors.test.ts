import { describe, expect, it } from "vitest";

import {
  API_ERROR_CODES,
  apiErrorCode,
  apiErrorMessageIn,
  apiErrorStatus,
  apiErrorText,
  fillPlaceholders,
  parseApiError,
} from "../apiErrors";

describe("API error texts", () => {
  it("translates a code in the interface language", () => {
    expect(apiErrorText("cart.empty", {}, "fr")).toBe("Votre panier est vide.");
    expect(apiErrorText("cart.empty", {}, "en-GB")).toBe("Your cart is empty.");
  });

  it("fills the placeholders from the details", () => {
    expect(
      apiErrorText(
        "cart.stock.insufficient",
        { product_name: "Écran", available: 2 },
        "fr",
      ),
    ).toBe(
      "« Écran » : il n’en reste que 2. Ajustez la quantité pour continuer.".replace(
        "’",
        "'",
      ),
    );
  });

  it("leaves the server fallback when it cannot say it right", () => {
    expect(apiErrorText("not.catalogued", {}, "fr")).toBeNull();
    // A placeholder without its value: no text with a hole.
    expect(apiErrorText("cart.stock.insufficient", {}, "fr")).toBeNull();
    expect(apiErrorText(null, {}, "fr")).toBeNull();
  });

  it("says why a promo code was refused", () => {
    expect(
      apiErrorText("checkout.discount.refused", { reason: "expired" }, "fr"),
    ).toBe("Ce code a expiré.");
    expect(
      apiErrorText(
        "checkout.discount.refused",
        { reason: "below_minimum", min_amount: "5000", currency: "XPF" },
        "en",
      ),
    ).toBe("This code applies from 5000 XPF of eligible items.");
    // An unknown reason: the code's own text.
    expect(
      apiErrorText("checkout.discount.refused", { reason: "new" }, "en"),
    ).toBe("This promo code cannot be applied.");
  });

  it("falls back on French for a language without catalogue", () => {
    expect(apiErrorText("cart.empty", {}, "ty")).toBe("Votre panier est vide.");
  });

  it("keeps an unknown placeholder as is", () => {
    expect(fillPlaceholders("{a} and {b}", { a: 1 })).toBe("1 and {b}");
  });

  it("catalogues the codes the frontends handle themselves", () => {
    for (const code of [
      "cart.price.changed",
      "cart.already_checked_out",
      "cart.stock.insufficient",
    ]) {
      expect(API_ERROR_CODES).toContain(code);
    }
  });
});

/** An axios-like error: only `response` matters. */
function httpError(status: number | undefined, data: unknown) {
  return Object.assign(new Error(`Request failed with status code ${status}`), {
    response: { status, data },
  });
}

describe("parseApiError", () => {
  it("reads an AppError envelope", () => {
    const err = httpError(409, {
      error: {
        code: "cart.stock.insufficient",
        message: "Only 2 left.",
        details: { available: 2 },
      },
    });
    expect(parseApiError(err)).toEqual({
      status: 409,
      code: "cart.stock.insufficient",
      details: { available: 2 },
      message: "Only 2 left.",
    });
    expect(apiErrorCode(err)).toBe("cart.stock.insufficient");
    expect(apiErrorStatus(err)).toBe(409);
  });

  it("reads FastAPI's detail, then a bare message", () => {
    expect(
      parseApiError(httpError(401, { detail: "Not authenticated" })),
    ).toEqual({
      status: 401,
      code: null,
      details: null,
      message: "Not authenticated",
    });
    expect(parseApiError(httpError(500, { message: "Boom" }))?.message).toBe(
      "Boom",
    );
  });

  it("skips blank texts and non-text details", () => {
    const err = httpError(422, {
      error: { code: 42, message: "  ", details: "x" },
      detail: [{ loc: ["body"], msg: "field required" }],
      message: "Invalid body",
    });
    expect(parseApiError(err)).toEqual({
      status: 422,
      code: null,
      details: null,
      message: "Invalid body",
    });
  });

  it("keeps the status of a response without a body", () => {
    expect(parseApiError({ response: { status: 404 } })).toEqual({
      status: 404,
      code: null,
      details: null,
      message: null,
    });
    expect(apiErrorStatus({ response: { data: {} } })).toBeNull();
  });

  it("is null without an HTTP response", () => {
    for (const err of [
      new Error("Network Error"),
      { response: undefined },
      { response: "x" },
      "boom",
      null,
      undefined,
    ]) {
      expect(parseApiError(err)).toBeNull();
      expect(apiErrorCode(err)).toBeNull();
      expect(apiErrorStatus(err)).toBeNull();
    }
  });
});

describe("apiErrorMessageIn", () => {
  it("prefers the catalogue's text of the code", () => {
    const err = httpError(400, {
      error: { code: "cart.empty", message: "Your cart is empty." },
    });
    expect(apiErrorMessageIn(err, "fr")).toBe("Votre panier est vide.");
    expect(apiErrorMessageIn(err, "en")).toBe("Your cart is empty.");
  });

  it("falls back on the server's text for an uncatalogued code", () => {
    const err = httpError(400, {
      error: { code: "not.catalogued", message: "Refused" },
    });
    expect(apiErrorMessageIn(err, "fr")).toBe("Refused");
    expect(apiErrorMessageIn(httpError(400, { detail: "Bad" }), "fr")).toBe(
      "Bad",
    );
    expect(apiErrorMessageIn(httpError(400, { message: "Odd" }), "fr")).toBe(
      "Odd",
    );
  });

  it("says the status fallback only when the server said nothing", () => {
    const fallbacks = { notFound: "Introuvable", forbidden: "Interdit" };
    expect(apiErrorMessageIn(httpError(404, {}), "fr", fallbacks)).toBe(
      "Introuvable",
    );
    expect(apiErrorMessageIn(httpError(403, ""), "fr", fallbacks)).toBe(
      "Interdit",
    );
    expect(
      apiErrorMessageIn(httpError(404, { detail: "Gone" }), "fr", fallbacks),
    ).toBe("Gone");
    expect(apiErrorMessageIn(httpError(404, {}), "fr")).toBeNull();
    expect(apiErrorMessageIn(httpError(500, {}), "fr", fallbacks)).toBeNull();
  });

  it("is null for what is not an HTTP error", () => {
    expect(apiErrorMessageIn(new Error("Network Error"), "fr")).toBeNull();
    expect(apiErrorMessageIn(null, "fr", { notFound: "x" })).toBeNull();
  });
});
