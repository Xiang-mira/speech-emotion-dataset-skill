/* Browser-only transport for the public listening demo. Production never loads this file. */
(() => {
  "use strict";

  const roles = ["r1", "r2"];
  const role = new URL(location.href).searchParams.get("reviewer") === "2" ? "r2" : "r1";
  const originalFetch = window.fetch.bind(window);
  const demoRoot = new URL("../", document.baseURI);
  const apiRoot = new URL("api/", document.baseURI);
  const storeKey = "speech-emotion-dataset-public-170-review-v1";
  const dataset = originalFetch(new URL("dataset.json", demoRoot), { credentials: "omit" }).then(response => {
    if (!response.ok) throw new Error("公开示例清单暂时无法读取。");
    return response.json();
  });

  const freshState = () => ({
    votes: { r1: {}, r2: {} }, finished: { r1: false, r2: false }, decisions: {}, events: []
  });
  let memory = freshState();

  function readState() {
    try {
      const raw = localStorage.getItem(storeKey);
      return raw ? JSON.parse(raw) : memory;
    } catch {
      return memory;
    }
  }

  function saveState(value) {
    memory = value;
    try {
      localStorage.setItem(storeKey, JSON.stringify(value));
    } catch {
      // Keep the current page functional when storage is unavailable.
    }
  }

  function record(saved, action, id, detail) {
    saved.events.push({ role, action, sample_id: id, detail, time: new Date().toISOString() });
  }

  function decisionFor(saved, id, votes) {
    if (saved.decisions[id]) return saved.decisions[id];
    if (votes.r1?.quality === "pass" && votes.r2?.quality === "pass" && votes.r1.label === votes.r2.label) {
      return { status: "final", version: 1, quality: "pass", label: votes.r1.label,
        reason: "双方判断一致", confirmations: roles };
    }
    return { status: "pending", version: 0, confirmations: [] };
  }

  function stateFor(doc, saved) {
    const isReview = roles.every(who => saved.finished[who]);
    const groups = {};
    const counts = { total: doc.samples.length, voted: 0, finalized: 0, disagreements: 0 };
    // Reviewer 2 has a distinct queue. Both queues retain stable sample IDs.
    const ordered = role === "r2" ? [...doc.samples].reverse() : doc.samples;
    const samples = ordered.map(row => {
      const id = row.sample_id;
      const votes = { r1: saved.votes.r1[id], r2: saved.votes.r2[id] };
      const sample = { sample_id: id, own_vote: votes[role] || null,
        audio_url: "/../audio/" + encodeURIComponent(id) + ".mp3", audio_error: "", text: row.text };
      counts.voted += Number(Boolean(sample.own_vote));
      if (isReview) {
        const disagreement = votes.r1.label !== votes.r2.label || votes.r1.quality !== votes.r2.quality;
        const final = decisionFor(saved, id, votes);
        const valid = final.status === "final" && final.quality === "pass";
        const total = groups[row.group] ||= { total: 0, both_valid: 0, agree_valid: 0, finalized: 0 };
        total.total += 1;
        if (votes.r1.quality === "pass" && votes.r2.quality === "pass") {
          total.both_valid += 1;
          total.agree_valid += Number(!disagreement);
        }
        total.finalized += Number(valid);
        counts.finalized += Number(valid);
        counts.disagreements += Number(disagreement);
        Object.assign(sample, { votes, final, initial_disagreement: disagreement });
      }
      return sample;
    });
    return { role, labels: doc.config.labels, review_mode: "joint", checkpoint: 20, counts,
      samples, finished: saved.finished, phase: isReview ? "review" : "independent", group_summary: groups };
  }

  function accept(doc, saved, action, body) {
    if (action === "finish") {
      if (saved.finished[role] || doc.samples.some(row => !saved.votes[role][row.sample_id])) {
        throw new Error("本轮还有未填写的样本，或已经提交。");
      }
      saved.finished[role] = true;
      record(saved, "提交整轮初审", "", "");
      return;
    }

    const id = body.sample_id;
    if (!doc.samples.some(row => row.sample_id === id)) throw new Error("示例样本编号不存在。");
    if (action === "vote") {
      if (saved.finished[role] || saved.votes[role][id]) throw new Error("该初审结果已保存。");
      const { label, quality, note } = body;
      if (!["pass", "reject", "uncertain"].includes(quality) ||
          (quality === "pass" ? !doc.config.labels.includes(label) : !note?.trim())) {
        throw new Error("请提交有效的情绪判断或说明音质问题。");
      }
      saved.votes[role][id] = { label, quality, note };
      record(saved, "初审", id, label || quality);
      return;
    }

    if (!roles.every(who => saved.finished[who])) throw new Error("请先提交两轮初审。");
    const votes = { r1: saved.votes.r1[id], r2: saved.votes.r2[id] };
    const current = decisionFor(saved, id, votes);
    if (body.version !== current.version) throw new Error("复核版本已更新，请刷新后重试。");
    if (action === "propose") {
      const { label, quality, reason } = body;
      if (!["pass", "reject"].includes(quality) || !reason?.trim() ||
          (quality === "pass" && !doc.config.labels.includes(label))) {
        throw new Error("请填写有效的结论和复核依据。");
      }
      saved.decisions[id] = { label, quality, reason, status: "proposed",
        version: current.version + 1, confirmations: [role] };
      record(saved, "提出复核", id, reason);
    } else {
      if (action !== "confirm" || current.status !== "proposed" || current.confirmations.includes(role)) {
        throw new Error("当前结论无法确认。");
      }
      saved.decisions[id] = { ...current, status: "final", confirmations: [...current.confirmations, role] };
      record(saved, "确认复核", id, current.label || current.quality);
    }
  }

  function jsonReply(value, status = 200) {
    return new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
  }

  window.fetch = async (input, options) => {
    const url = new URL(input instanceof Request ? input.url : input, document.baseURI);
    const isDemoApi = url.origin === apiRoot.origin && url.pathname.startsWith(apiRoot.pathname);
    if (!isDemoApi) return originalFetch(input, options);
    const action = url.pathname.slice(apiRoot.pathname.length);
    try {
      const doc = await dataset;
      const saved = readState();
      if (action === "state" && !options?.method) return jsonReply(stateFor(doc, saved));
      if (!["vote", "finish", "propose", "confirm"].includes(action) || options?.method !== "POST") {
        return jsonReply({ error: "演示接口不存在。" }, 404);
      }
      accept(doc, saved, action, JSON.parse(options.body));
      saveState(saved);
      return jsonReply({ ok: true });
    } catch (error) {
      return jsonReply({ error: error.message }, 400);
    }
  };

  function node(tag, text, className) {
    const item = document.createElement(tag);
    item.textContent = text;
    if (className) item.className = className;
    return item;
  }

  function button(text, action) {
    const item = node("button", text);
    item.type = "button";
    item.addEventListener("click", action);
    return item;
  }

  function tell(text, isError = false) {
    const notice = document.getElementById("message");
    notice.hidden = false;
    notice.textContent = text;
    notice.className = isError ? "bad" : "";
  }

  async function fillCurrentRole() {
    const doc = await dataset;
    const saved = readState();
    if (saved.finished[role]) {
      tell("当前角色已提交。可以切换到另一位听审人，或进入共同复核。");
      return;
    }
    const opposite = role === "r1" ? "r2" : "r1";
    // Seed a practice disagreement in an unfilled sample, keeping all manual votes intact.
    const practice = saved.finished[opposite] ? doc.samples.find(row =>
      !saved.votes[role][row.sample_id] && saved.votes[opposite][row.sample_id]?.quality === "pass"
    ) : null;
    doc.samples.forEach(row => {
      if (saved.votes[role][row.sample_id]) return;
      const label = row === practice
        ? doc.config.labels.find(choice => choice !== saved.votes[opposite][row.sample_id].label)
        : row.intended_label;
      saved.votes[role][row.sample_id] = { label, quality: "pass", note: "公开演示模拟初审" };
    });
    saved.finished[role] = true;
    record(saved, "模拟填充并提交", "", "仅填充本角色尚未判断的样本");
    saveState(saved);
    document.getElementById("refresh").click();
  }

  function csvField(value) {
    let formatted = String(value ?? "");
    // Treat visitor-authored comments as text when opening the demo export in a spreadsheet.
    if (/^[\s]*[=+@-]/.test(formatted) || /^[\t\r\n]/.test(formatted)) formatted = "'" + formatted;
    return '"' + formatted.replaceAll('"', '""') + '"';
  }

  async function downloadDemo(kind) {
    const saved = readState();
    const view = stateFor(await dataset, saved);
    if (view.phase !== "review") return;
    const rows = kind === "audit.csv"
      ? [["time", "role", "sample_id", "action", "detail"],
        ...saved.events.map(item => [item.time, item.role, item.sample_id, item.action, item.detail])]
      : [["sample_id", "demo_label", "initial_disagreement", "version", "quality"],
        ...view.samples.map(({ sample_id, final, initial_disagreement }) => [
          sample_id, final.status === "final" && final.quality === "pass" ? final.label : "",
          initial_disagreement, final.version, final.status === "final" ? final.quality : "pending"
        ])];
    const file = new Blob(["\ufeff", rows.map(row => row.map(csvField).join(",")).join("\r\n")],
      { type: "text/csv;charset=utf-8" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(file);
    link.download = "public-demo-" + kind;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  document.addEventListener("click", event => {
    const link = event.target.closest("a[download]");
    const kind = link?.getAttribute("download");
    if (kind !== "final.csv" && kind !== "audit.csv") return;
    event.preventDefault();
    downloadDemo(kind).catch(error => tell(error.message, true));
  });

  document.title = "语音情绪听审 · 170 条公开演示";
  const panel = node("section", "", "panel");
  panel.setAttribute("aria-label", "公开演示控制");
  panel.style.cssText = "padding:16px 18px;margin-bottom:16px;display:grid;gap:10px;";
  panel.append(node("h2", "170 条公开听审演示"), node("p",
    "音频为合成示例。两位听审角色的记录只保存在当前浏览器，导出的结论属于演示数据。", "hint"));
  const actions = node("nav", "", "row");
  actions.setAttribute("aria-label", "切换演示听审角色");
  roles.forEach((who, index) => {
    const target = new URL(location.href);
    target.searchParams.set("reviewer", String(index + 1));
    const link = node("a", `听审人 ${index + 1}`, "download");
    link.href = target.href;
    if (role === who) {
      link.setAttribute("aria-current", "page");
      link.style.cssText = "background:var(--green);color:white;border-color:var(--green);";
    }
    actions.append(link);
  });
  actions.append(button("模拟填写本轮剩余样本并提交", () => fillCurrentRole()
    .catch(error => tell(error.message, true))), button("重置本浏览器演示", () => {
    if (!confirm("清空此浏览器的两位演示听审记录？")) return;
    saveState(freshState());
    document.getElementById("refresh").click();
  }));
  panel.append(actions, node("p", "可以先听一条并提交判断。要体验分歧复核，分别切换两位角色并提交本轮。", "hint"));
  document.getElementById("message").before(panel);
})();
