"use strict";

const cardNumberInput = document.querySelector("#card_number");
const expiryDateInput = document.querySelector("#expiry_date");

if (cardNumberInput) {
  cardNumberInput.addEventListener("input", () => {
    const digits = cardNumberInput.value.replace(/\D/g, "").slice(0, 19);
    cardNumberInput.value = digits.match(/.{1,4}/g)?.join("-") ?? "";
  });
}

if (expiryDateInput) {
  expiryDateInput.addEventListener("input", () => {
    const digits = expiryDateInput.value.replace(/\D/g, "").slice(0, 6);
    expiryDateInput.value = digits.length > 2
      ? `${digits.slice(0, 2)}/${digits.slice(2)}`
      : digits;
  });
}
