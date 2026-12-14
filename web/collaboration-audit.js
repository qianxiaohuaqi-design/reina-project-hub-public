"use strict";

const collaborationAudit = (() => {
    const byId = id => document.getElementById(id);
    const filters = ["member_id", "module", "action", "outcome", "start", "end"];
    const queryKeys = [...filters, "page", "snapshot"];
    const outcomes = {applied: "已执行", pending: "待审批", approved: "已批准", rejected: "已拒绝"};
    const moduleLabels = {
        access: "一次性访问", activity: "项目活动", binding: "连接绑定", daily: "日常",
        feature: "功能", legacy: "旧日记迁移", member: "成员", milestone: "里程碑", policy: "权限",
        project: "项目", shared: "共同空间", studio: "工作室", task: "任务",
    };
    const moduleName = module => Object.hasOwn(moduleLabels, module) ? moduleLabels[module] : module;
    const resourceStates = {
        present: "存在", trash: "在回收站", removed: "已删除", archived: "已归档", enabled: "已启用", disabled: "已禁用",
    };
    const errors = {401: "请登录工作区后查看审计记录。", 404: "找不到这条审计记录。", 422: "审计筛选或记录编号无效。"};

    function element(tag, content) {
        const result = document.createElement(tag);
        result.append(content);
        return result;
    }

    function context(search) {
        const source = new URLSearchParams(search);
        const result = new URLSearchParams();
        for (const key of queryKeys) {
            if (source.get(key)) result.set(key, source.get(key));
        }
        return result;
    }

    function listUrl(params) {
        return "/collaboration/" + (params.size ? "?" + params : "") + "#audit";
    }

    async function fetchAudit(suffix) {
        const response = await fetch("/api/collaboration/audit" + suffix, {credentials: "same-origin"});
        if (!response.ok) throw new Error(errors[response.status] || "暂时无法加载审计记录。");
        return response.json();
    }

    function timestamp(iso, zone) {
        const date = new Date(iso);
        const format = new Intl.DateTimeFormat("sv-SE", {
            timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit",
            hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
        });
        const time = element("time", format.format(date));
        time.dateTime = iso;
        return time;
    }

    function renderRecovery(recovery) {
        const link = byId("audit-recovery-link");
        const steps = byId("audit-recovery-steps");
        link.href = recovery.href;
        link.textContent = "打开 Studio";
        if (recovery.kind === "studio_history") {
            const versions = recovery.revisions.map(revision => "r" + revision).join("、");
            steps.textContent = "在 Studio 打开当前文件并选择「历史版本」。工作室可选的历史版本有 " + versions + "。";
        } else if (recovery.kind === "studio_trash") {
            steps.textContent = "在 Studio 打开「回收站」，按当前名称找到该资源并选择「恢复」。";
        } else if (recovery.kind === "project_archive") {
            link.textContent = "打开 Daylight";
            steps.textContent = "在「项目管理」筛选「已归档」，打开该项目并编辑「当前阶段」。";
        }
        byId("audit-recovery").hidden = false;
    }

    async function openDetail() {
        const back = byId("audit-back");
        back.href = listUrl(context(location.search));
        byId("audit-detail-title").focus();
        const status = byId("audit-detail-status");
        const detail = byId("audit-detail");
        const id = location.pathname.split("/").at(-1);
        try {
            const {item, timezone, module, resource, recovery} = await fetchAudit("/" + encodeURIComponent(id));
            const fields = [
                ["记录编号", "#" + item.id],
                ["操作者", item.actor === "human" ? "我" : item.actor],
                ["模块", moduleName(module)],
                ["操作", item.action],
                ["结果", outcomes[item.outcome] || item.outcome],
                ["时间", timestamp(item.created_at, timezone)],
                ["工作区时区", timezone],
            ];
            const note = byId("audit-context");
            if (resource) {
                fields.push(["资源类型", resource.kind], ["资源 ID", resource.id]);
                if (resource.label) fields.push(["当前名称", resource.label]);
                if (resource.state) fields.push(["当前状态", resourceStates[resource.state]]);
                if (resource.revision !== undefined) fields.push(["当前修订", "r" + resource.revision]);
                if (resource.day) fields.push(["记录日期", resource.day]);
                if (resource.entry_id) fields.push(["所属文件 ID", resource.entry_id]);
                note.textContent = "资源字段显示当前状态。";
            } else if (module === "access" || item.outcome !== "applied") {
                note.textContent = "此事件记录审批或一次性访问的状态。";
            } else {
                note.textContent = "此事件没有可核验的资源。";
            }
            for (const [label, value] of fields) {
                detail.append(element("dt", label), element("dd", value));
            }
            if (recovery) renderRecovery(recovery);
            status.textContent = "";
            detail.hidden = false;
            note.hidden = false;
        } catch (error) {
            status.textContent = error.message;
        }
    }

    const form = byId("audit-filters");
    if (!form) {
        openDetail();
        return;
    }

    const list = byId("audit-list");
    const status = byId("audit-status");
    const pages = byId("audit-pages");
    let current = context(location.hash === "#audit" ? location.search : "");
    let latestRequest = 0;
    let actors = [];
    let memberName = id => id === "human" ? "我" : id;

    function setChoices(name, choices, selected, label = value => value) {
        const select = form.elements.namedItem(name);
        const all = select.options[0];
        const values = new Set(choices);
        if (selected) values.add(selected);
        select.replaceChildren(all, ...Array.from(values, value => new Option(label(value), value)));
        select.value = selected;
    }

    function updateMemberNames(displayName) {
        memberName = displayName;
        setChoices("member_id", actors, form.elements.member_id.value, memberName);
        for (const name of list.querySelectorAll("[data-audit-actor]")) {
            name.textContent = memberName(name.dataset.auditActor);
        }
    }

    function render(data, params) {
        actors = data.actors;
        setChoices("member_id", actors, params.get("member_id") || "", memberName);
        setChoices("module", data.modules, params.get("module") || "", moduleName);
        setChoices("action", data.actions, params.get("action") || "");
        for (const key of ["outcome", "start", "end"]) form.elements.namedItem(key).value = params.get(key) || "";

        byId("audit-timezone").textContent = "工作区时区 · " + data.timezone;
        const totalPages = Math.max(1, Math.ceil(data.total / data.limit));
        status.textContent = data.items.length
            ? `第 ${data.page} / ${totalPages} 页，共 ${data.total} 条`
            : "没有符合条件的审计记录。";
        pages.hidden = totalPages === 1 && data.page === 1;
        byId("audit-previous").disabled = data.page <= 1;
        byId("audit-next").disabled = data.page >= totalPages;

        const rows = data.items.map(item => {
            const row = document.createElement("li");
            row.className = "entry";
            const name = element("span", memberName(item.actor));
            name.dataset.auditActor = item.actor;
            const metadata = element("p", timestamp(item.created_at, data.timezone));
            metadata.append(" · ", name, " · ", item.action, " · ", outcomes[item.outcome] || item.outcome);
            const link = element("a", "查看审计记录 #" + item.id);
            link.href = "/collaboration/audit/" + item.id + "?" + params;
            row.append(metadata, link);
            return row;
        });
        list.replaceChildren(...rows);
    }

    async function load(params = current, focus = false) {
        const request = ++latestRequest;
        list.setAttribute("aria-busy", "true");
        status.textContent = "正在加载审计记录…";
        try {
            const data = await fetchAudit(params.size ? "?" + params : "");
            if (request !== latestRequest) return;
            current = new URLSearchParams(params);
            current.set("snapshot", data.snapshot);
            render(data, current);
            if (!byId("review").hidden) history.replaceState(null, "", listUrl(current));
        } catch (error) {
            if (request !== latestRequest) return;
            status.textContent = error.message;
            list.replaceChildren();
            pages.hidden = true;
        } finally {
            if (request === latestRequest) {
                list.setAttribute("aria-busy", "false");
                if (focus && !byId("review").hidden) status.focus();
            }
        }
    }

    function changePage(step) {
        const next = new URLSearchParams(current);
        next.set("page", Number(current.get("page") || 1) + step);
        load(next, true);
    }

    form.addEventListener("submit", event => {
        event.preventDefault();
        const values = new FormData(form);
        const start = values.get("start"), end = values.get("end");
        if (start && end && start > end) {
            status.textContent = "开始日期不能晚于结束日期。";
            form.elements.end.focus();
            return;
        }
        load(context(values));
    });
    form.addEventListener("reset", event => {
        event.preventDefault();
        load(new URLSearchParams());
    });
    byId("audit-previous").onclick = () => changePage(-1);
    byId("audit-next").onclick = () => changePage(1);

    for (const panel of document.querySelectorAll("[data-panel]:not([data-panel='review'])")) {
        panel.addEventListener("click", () => {
            if (location.hash === "#audit") history.replaceState(null, "", location.pathname);
        });
    }

    function refresh() {
        const params = new URLSearchParams(current);
        params.delete("page");
        params.delete("snapshot");
        return load(params);
    }

    return {load, refresh, updateMemberNames};
})();
