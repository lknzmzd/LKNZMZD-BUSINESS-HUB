"use strict";
const form = document.querySelector("#product-form");
const status = document.querySelector("#status");
const cancel = document.querySelector("#cancel");
const submit = form.querySelector('button[type="submit"]');
let editing = null;

document.querySelectorAll(".edit").forEach(button => button.addEventListener("click", async () => {
    try {
        const response = await fetch("/api/products");
        if (!response.ok) throw new Error("Unable to load product");
        const product = (await response.json()).find(p => String(p.id) === button.dataset.id);
        if (!product) throw new Error("Product no longer exists");
        editing = product.id;
        for (const field of ["name", "stage", "notes"]) form.elements[field].value = product[field];
        document.querySelector("#form-title").textContent = "Edit product";
        cancel.hidden = false;
        form.elements.name.focus();
    } catch (error) { status.textContent = error.message; }
}));

cancel.addEventListener("click", () => {
    editing = null;
    form.reset();
    document.querySelector("#form-title").textContent = "Add product";
    cancel.hidden = true;
    status.textContent = "";
});

form.addEventListener("submit", async event => {
    event.preventDefault();
    submit.disabled = true;
    status.textContent = "Saving…";
    try {
        const response = await fetch(editing === null ? "/api/products" : "/api/products/" + editing, {
            method: editing === null ? "POST" : "PUT",
            headers: {"Content-Type": "application/json", "X-Business-Hub-Request": "1"},
            body: JSON.stringify(Object.fromEntries(new FormData(form)))
        });
        if (!response.ok) {
            const body = await response.json();
            throw new Error(typeof body.detail === "string" ? body.detail : "Check the product fields");
        }
        location.reload();
    } catch (error) {
        status.textContent = error.message;
        submit.disabled = false;
    }
});
