"use strict";
const $ = (id) => document.getElementById(id);
let selected = null,
  refreshing = false,
  jobs = [],
  sampleFile = null;
function node(tag, text, cls) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
function message(text) {
  $("message").textContent = text;
  $("message").hidden = false;
  clearTimeout(message.timer);
  message.timer = setTimeout(() => ($("message").hidden = true), 7000);
}
async function api(path, options = {}) {
  const response = await fetch(path, options);
  if (!response.ok) {
    let detail = "Request failed";
    try {
      const data = await response.json();
      detail =
        typeof data.detail === "string"
          ? data.detail
          : "Check the supplied values.";
    } catch {}
    throw new Error(detail);
  }
  return response.json();
}
function seconds(value) {
  return value == null ? "—" : `${Number(value).toFixed(2)} s`;
}
function pill(state) {
  return node("span", state, `pill ${state}`);
}
function metric(value, label) {
  const block = node("div", undefined, "metric");
  block.append(node("strong", value), node("span", label));
  return block;
}
function changePanel(name) {
  for (const key of ["jobs", "experiments", "learn"]) {
    $(`${key}-panel`).hidden = key !== name;
    $(`${key}-tab`).classList.toggle("active", key === name);
  }
  if (name === "experiments")
    loadExperiments().catch((e) => message(e.message));
}
for (const name of ["jobs", "experiments", "learn"])
  $(`${name}-tab`).onclick = () => changePanel(name);
$("operation").onchange = () => {
  const clean = $("operation").value === "clean";
  $("clean-options").hidden = !clean;
  $("operation-help").textContent = clean
    ? "Create a cleaned copy with only the transformations you select."
    : "Understand missing values, duplicates and numeric columns.";
};
$("file-input").onchange = () => {
  sampleFile = null;
  $("file-label").textContent =
    $("file-input").files[0]?.name || "Choose a CSV file";
};
$("sample").onclick = () => {
  let rows = ["order_id,category,amount"];
  for (let i = 0; i < 3000; i++) {
    const base = Math.floor(i / 2);
    rows.push(
      `${base}, category_${base % 5} ,${base % 17 === 0 ? "" : (base % 300) + ".50"}`,
    );
  }
  sampleFile = new File([rows.join("\n")], "sample-orders.csv", {
    type: "text/csv",
  });
  const transfer = new DataTransfer();
  transfer.items.add(sampleFile);
  $("file-input").files = transfer.files;
  $("file-label").textContent = sampleFile.name;
  message(
    "Generated sample selected. Choose an operation and add it to the queue.",
  );
};
$("submit-form").onsubmit = async (event) => {
  event.preventDefault();
  const file = sampleFile || $("file-input").files[0];
  if (!file) return message("Choose a CSV file first.");
  if (file.size > 25 * 1024 * 1024)
    return message("CSV files must be no larger than 25 MB.");
  const body = new FormData();
  body.append("file", file);
  body.append("operation", $("operation").value);
  body.append("trim", $("trim").checked);
  body.append("deduplicate", $("deduplicate").checked);
  $("submit").disabled = true;
  try {
    const result = await api("/api/jobs", {
      method: "POST",
      body,
      headers: { "Idempotency-Key": crypto.randomUUID() },
    });
    selected = result.id;
    message("Job added. A local worker will pick it up.");
    await refresh();
  } catch (e) {
    message(e.message);
  } finally {
    $("submit").disabled = false;
  }
};
$("policy").onchange = async () => {
  try {
    await api("/api/policy", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ policy: $("policy").value }),
    });
    message(
      "Scheduling policy updated for future claims. Running jobs continue.",
    );
  } catch (e) {
    message(e.message);
  }
};
$("refresh").onclick = () => refresh().catch((e) => message(e.message));
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try {
    const [current, workers, health] = await Promise.all([
      api("/api/jobs"),
      api("/api/workers"),
      api("/api/health"),
    ]);
    jobs = current;
    if (document.activeElement !== $("policy"))
      $("policy").value = health.policy;
    $("overview").replaceChildren(
      metric(jobs.filter((j) => j.state === "queued").length, "Queued"),
      metric(jobs.filter((j) => j.state === "running").length, "Running"),
      metric(
        jobs.filter((j) => j.state === "succeeded").length,
        "Completed in recent 100",
      ),
      metric(workers.filter((w) => w.alive).length, "Active workers"),
    );
    $("job-count").textContent = jobs.length;
    $("empty").hidden = jobs.length > 0;
    $("job-list").replaceChildren();
    for (const job of jobs) {
      const row = node("tr");
      if (job.id === selected) row.className = "selected";
      const file = node("td");
      file.append(
        node("strong", job.filename),
        node(
          "small",
          `${job.operation} · ${(job.input_bytes / 1024).toFixed(1)} KB`,
        ),
      );
      const state = node("td");
      state.append(pill(job.state));
      const estimate = node("td", seconds(job.predicted_seconds));
      const action = node("td");
      const button = node("button", "View ↗", "text-button");
      button.setAttribute(
        "aria-label",
        `View ${job.filename} ${job.id.slice(0, 8)}`,
      );
      button.onclick = () => {
        selected = job.id;
        refresh().catch((e) => message(e.message));
      };
      action.append(button);
      row.append(file, state, estimate, action);
      $("job-list").append(row);
    }
    $("workers").replaceChildren();
    if (!workers.length)
      $("workers").append(
        node("p", "No workers yet. Run python -m queuepilot start.", "help"),
      );
    for (const worker of workers) {
      const line = node("div", undefined, "worker");
      line.append(
        node("span", `Worker ${worker.id.slice(0, 8)}`),
        node(
          "small",
          worker.alive
            ? worker.current_job
              ? "Processing"
              : "Ready"
            : "Offline",
        ),
      );
      $("workers").append(line);
    }
    if (selected) await loadDetail(selected);
  } finally {
    refreshing = false;
  }
}
async function loadDetail(id) {
  const job = await api(`/api/jobs/${id}`);
  if (id !== selected) return;
  const area = $("detail");
  area.className = "detail";
  area.replaceChildren(
    node("p", job.filename, "detail-title"),
    pill(job.state),
  );
  const progress = node("progress");
  progress.max = 100;
  progress.value = job.progress;
  progress.setAttribute("aria-label", "Job progress");
  area.append(progress);
  const dl = node("dl");
  for (const [label, value] of [
    ["Operation", job.operation],
    ["Attempt", `${job.attempts} / ${job.max_attempts}`],
    [
      "Estimate",
      `${seconds(job.predicted_seconds)} · ${job.prediction_source}`,
    ],
    ["Actual duration", seconds(job.duration_seconds)],
    ["Rows", job.rows_count ?? "—"],
    ["Created", new Date(job.created_at).toLocaleString()],
  ])
    dl.append(node("dt", label), node("dd", value));
  area.append(dl);
  if (job.error) area.append(node("p", job.error, "help"));
  const actions = node("div", undefined, "actions");
  if (["queued", "running"].includes(job.state)) {
    const cancel = node(
      "button",
      job.cancel_requested ? "Cancellation requested" : "Cancel job",
      "secondary",
    );
    cancel.disabled = job.cancel_requested;
    cancel.onclick = () => mutate(id, "cancel");
    actions.append(cancel);
  }
  if (["failed", "cancelled"].includes(job.state)) {
    const retry = node("button", "Retry job", "secondary");
    retry.onclick = () => mutate(id, "retry");
    actions.append(retry);
  }
  if (job.state === "succeeded")
    for (const artifact of job.operation === "clean"
      ? ["summary.json", "cleaned.csv"]
      : ["summary.json"]) {
      const link = node("a", `Download ${artifact} ↓`);
      link.href = `/api/jobs/${id}/results/${artifact}`;
      actions.append(link);
    }
  area.append(actions);
  if (job.attempt_history.length) {
    area.append(node("h3", "Attempt history"));
    for (const attempt of job.attempt_history)
      area.append(
        node(
          "p",
          `#${attempt.number} · ${attempt.state} · ${seconds(attempt.duration_seconds)}${attempt.error ? " · " + attempt.error : ""}`,
          "help",
        ),
      );
  }
  if (job.summary) {
    area.append(
      node("h3", "Result summary"),
      node("pre", JSON.stringify(job.summary, null, 2)),
    );
  }
}
async function mutate(id, action) {
  try {
    await api(`/api/jobs/${id}/${action}`, { method: "POST" });
    await refresh();
  } catch (e) {
    message(e.message);
  }
}
async function loadExperiments() {
  const [model, experiment] = await Promise.all([
    api("/api/model"),
    api("/api/experiments"),
  ]);
  const area = $("model");
  area.replaceChildren(
    node(
      "p",
      model.trained
        ? "Random forest ready"
        : "Simple operation-median baseline",
      "detail-title",
    ),
    node(
      "p",
      `${model.successful_samples} successful user-job samples`,
      "help",
    ),
  );
  if (model.metrics)
    area.append(
      node(
        "p",
        `Held-out MAE: model ${seconds(model.metrics.model_mae_seconds)} · baseline ${seconds(model.metrics.baseline_mae_seconds)}`,
      ),
      node(
        "p",
        `${model.metrics.training_files} training files / ${model.metrics.test_files} test files · ${model.metrics.group_overlap} overlapping files`,
        "help",
      ),
    );
  const results = $("experiments");
  results.replaceChildren();
  if (!experiment.metrics)
    return results.append(
      node("p", experiment.detail || "No saved experiment yet.", "help"),
    );
  results.append(
    node(
      "p",
      `${experiment.measured_jobs} measured jobs from ${experiment.distinct_files} generated CSV files.`,
    ),
    node(
      "p",
      `Prediction MAE: ${seconds(experiment.metrics.model_mae_seconds)} model / ${seconds(experiment.metrics.baseline_mae_seconds)} baseline.`,
    ),
  );
  for (const [label, data] of [
    ["Measured execution — two live workers", experiment.live],
    ["Simulated scheduling — fixed measured durations", experiment.replays],
  ]) {
    results.append(node("h3", label));
    const table = node("table"),
      head = node("tr");
    for (const title of ["Policy", "Mean wait", "P95 completion", "Max wait"])
      head.append(node("th", title));
    table.append(head);
    for (const row of data) {
      const tr = node("tr");
      for (const value of [
        row.policy + (row.seed ? ` / seed ${row.seed}` : ""),
        seconds(row.mean_wait_seconds),
        seconds(row.p95_completion_seconds),
        seconds(row.max_wait_seconds),
      ])
        tr.append(node("td", value));
      table.append(tr);
    }
    results.append(table);
  }
  results.append(node("h3", "Limits of this evidence"));
  for (const limit of experiment.limitations)
    results.append(node("p", limit, "help"));
}
$("train").onclick = async () => {
  $("train").disabled = true;
  try {
    await api("/api/model/train", { method: "POST" });
    message(
      "Model trained locally. Review held-out results before changing policy.",
    );
    await loadExperiments();
  } catch (e) {
    message(e.message);
  } finally {
    $("train").disabled = false;
  }
};
refresh().catch((e) => message(e.message));
setInterval(() => {
  if (!$("jobs-panel").hidden) refresh().catch((e) => message(e.message));
}, 2000);
