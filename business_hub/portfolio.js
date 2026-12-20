"use strict";
let saving = false;
for (const form of document.querySelectorAll("form[data-kind][data-product]")) {
    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (saving) return;
        const body = {kind: form.dataset.kind, ...Object.fromEntries(new FormData(form))};
        for (const key of ["minutes","threshold","measured","plan_id"]) {
            if (Object.hasOwn(body,key)) body[key] = body[key] === "" ? null : Number(body[key]);
        }
        const status = form.querySelector(".form-status");
        const submit = form.querySelector('button[type="submit"]');
        saving = true; submit.disabled = true; status.textContent = "Recording…";
        try {
            const response = await fetch("/api/portfolio/" + form.dataset.product + "/events", {
                method: "POST",
                headers: {"Content-Type":"application/json","X-Business-Hub-Request":"1"},
                body: JSON.stringify(body)
            });
            if (!response.ok) {
                const {detail} = await response.json();
                throw new Error(typeof detail === "string" ? detail :
                    Array.isArray(detail) ? detail.map(x=>x.msg).join("; ") : "Unable to record activity");
            }
            location.reload();
        } catch (error) {
            status.textContent = error.message; saving = false; submit.disabled = false;
        }
    });
}
