"use strict";
const specs = {
    objective: {url:"/api/objectives", key:"objectives", numeric:["target","observed"], nullable:["observed","observed_on"]},
    opportunity: {url:"/api/opportunities", key:"opportunities", numeric:["product_id"], nullable:["evidence_on"]}
};
const editors = {};
const editButtons = [...document.querySelectorAll(".intel-edit")];
for (const [kind, spec] of Object.entries(specs)) {
    const form = document.getElementById(kind + "-form");
    const title = document.getElementById(kind + "-title");
    const status = form.querySelector(".form-status");
    const cancel = form.querySelector(".cancel");
    const submit = form.querySelector('button[type="submit"]');
    let editing = null, saving = false;
    const reset = () => {
        editing = null; form.reset(); title.textContent = "Add " + kind;
        cancel.hidden = true; status.textContent = "";
    };
    cancel.addEventListener("click", reset);
    editors[kind] = {
        busy: () => saving,
        load(record) {
            editing = record.id;
            for (const field of form.elements) {
                if (field.name && Object.hasOwn(record, field.name)) field.value = record[field.name] ?? "";
            }
            title.textContent = "Edit " + kind;
            cancel.hidden = false; status.textContent = "";
            form.scrollIntoView({block:"start"}); form.querySelector("input").focus();
        },
        error(message) { status.textContent = message; form.scrollIntoView({block:"start"}); }
    };
    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (saving) return;
        const body = Object.fromEntries(new FormData(form));
        for (const key of spec.nullable) if (body[key] === "") body[key] = null;
        for (const key of spec.numeric) if (body[key] !== null) body[key] = Number(body[key]);
        saving = true; submit.disabled = true; cancel.disabled = true;
        editButtons.forEach(b => b.disabled = true);
        status.textContent = "Saving…";
        try {
            const response = await fetch(spec.url + (editing === null ? "" : "/" + editing), {
                method: editing === null ? "POST" : "PUT",
                headers: {"Content-Type":"application/json","X-Business-Hub-Request":"1"},
                body: JSON.stringify(body)
            });
            if (!response.ok) {
                const error = await response.json();
                const detail = error.detail;
                throw new Error(typeof detail === "string" ? detail :
                    Array.isArray(detail) ? detail.map(x => x.msg).join("; ") : "Unable to save record");
            }
            location.reload();
        } catch (error) {
            status.textContent = error.message; saving = false; submit.disabled = false;
            cancel.disabled = false; editButtons.forEach(b => b.disabled = false);
        }
    });
}
let editRequest = 0;
for (const button of editButtons) button.addEventListener("click", async () => {
    const token = ++editRequest, kind = button.dataset.kind;
    if (Object.values(editors).some(e => e.busy())) return;
    try {
        const response = await fetch("/api/intelligence");
        if (!response.ok) throw new Error("Unable to load record");
        const data = await response.json();
        if (token !== editRequest || Object.values(editors).some(e => e.busy())) return;
        const record = data[specs[kind].key].find(x => String(x.id) === button.dataset.id);
        if (!record) throw new Error("Record no longer exists");
        editors[kind].load(record);
    } catch (error) {
        if (token === editRequest) editors[kind].error(error.message);
    }
});
