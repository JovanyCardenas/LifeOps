(() => {
    const form = document.querySelector("[data-rotation]");
    if (!form) return;

    const input = form.elements.usernames;
    const roster = form.querySelector("[data-rotation-order]");
    const picker = form.querySelector("#rotation-member");
    const add = form.querySelector("[data-rotation-add]");
    const status = form.querySelector("[data-rotation-status]");
    const names = input.value.split(",").map(name => name.trim()).filter(Boolean);

    function move(index, destination) {
        const [name] = names.splice(index, 1);
        names.splice(destination, 0, name);
        render();
        roster.children[destination].querySelector("button:not(:disabled)").focus();
        status.textContent = name + " moved to position " + (destination + 1);
    }

    function render(sync = true) {
        if (sync) input.value = names.join(", ");
        roster.replaceChildren();
        names.forEach((name, index) => {
            const row = document.createElement("li");
            row.className = "flow-row";
            const label = document.createElement("strong");
            label.textContent = name;
            const actions = document.createElement("div");
            actions.className = "workflow-actions";
            function button(text, action, disabled = false) {
                const control = document.createElement("button");
                control.type = "button";
                control.className = "btn compact-button";
                control.textContent = text;
                control.setAttribute("aria-label", text + " " + name);
                control.disabled = disabled;
                control.addEventListener("click", action);
                actions.append(control);
            }
            button("Move up", () => move(index, index - 1), index === 0);
            button("Move down", () => move(index, index + 1), index === names.length - 1);
            button("Remove", () => {
                names.splice(index, 1);
                render();
                picker.focus();
                status.textContent = name + " removed";
            });
            row.append(label, actions);
            roster.append(row);
        });
        for (const option of picker.options) option.disabled = names.includes(option.value);
        add.disabled = !picker.value;
        form.querySelector("[data-rotation-empty]").hidden = names.length > 0;
    }

    picker.addEventListener("change", () => { add.disabled = !picker.value; });
    add.addEventListener("click", () => {
        if (!picker.value || names.includes(picker.value)) return;
        const name = picker.value;
        names.push(name);
        picker.value = "";
        render();
        picker.focus();
        status.textContent = name + " added";
    });
    input.type = "hidden";
    const label = form.querySelector('label[for="' + input.id + '"]');
    if (label) label.hidden = true;
    const help = document.getElementById(input.id + "_helptext");
    if (help) help.hidden = true;
    form.querySelector("[data-rotation-editor]").hidden = false;
    render(false);
})();
