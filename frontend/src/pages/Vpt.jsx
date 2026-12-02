import React, { useEffect, useState } from "react";
import { api } from "../api";

// VPT-14 核读投影真源：听册面 / 听投影 两臂同屏对拍，
// 摘要卡片与册面现读并排，滞后标、刷新回执、回退痕全旁证。
export default function Vpt() {
  const [dual, setDual] = useState(null);
  const [lag, setLag] = useState(null);
  const [receipts, setReceipts] = useState([]);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const load = () =>
    Promise.all([
      api("/VPT-14/核读廊/双臂对拍"),
      api("/VPT-14/投影/滞后标"),
      api("/VPT-14/投影/回执"),
    ])
      .then(([d, l, r]) => { setDual(d); setLag(l); setReceipts(r); })
      .catch((e) => setErr(String(e.message || e)));

  useEffect(() => { load(); }, []);

  const refresh = (failAt = "") => {
    setBusy(true);
    api("/VPT-14/投影/刷新", {
      method: "POST",
      body: JSON.stringify(failAt ? { fail_at: failAt } : {}),
    })
      .then(load)
      .catch((e) => setErr(String(e.message || e)))
      .finally(() => setBusy(false));
  };

  const Card = ({ title, arm }) => {
    const b = dual?.[arm];
    if (!b) return null;
    const c = b["摘要卡片"];
    return (
      <div className="vpt-arm">
        <h3>{title} <span className="pill">{b["真源策略"]}</span></h3>
        <div className="stats">
          {Object.entries(c)
            .filter(([k]) => ["在册设备", "开闸中会话", "有效凭证", "在线灯亮"].includes(k))
            .map(([k, v]) => (
              <div className="stat" key={k}><span>{k}</span><b>{v}</b></div>
            ))}
        </div>
        <div className="vpt-note">
          真源：{c["真源"]} · 投影版本 {c["proj_version"]} · 册面水位 {c["ledger_head"]}
        </div>
        <div className="vpt-note">
          册面现读会话：
          {b["册面现读"]["会话"].map((s) => (
            <span className="pill" key={s.id}>会话{s.id}={s.status}</span>
          ))}
        </div>
      </div>
    );
  };

  return (
    <div className="panel">
      <h2>VPT-14 核读投影真源</h2>
      <div className="row">
        <button disabled={busy} onClick={() => refresh()}>刷新投影</button>
        <button className="warn" disabled={busy} onClick={() => refresh("摘要")}>
          模拟半截失败（摘要步）
        </button>
      </div>
      {err && <div className="err">{err}</div>}

      {lag && (
        <div className={"vpt-lag" + (lag["滞后"] ? " bad" : "")}>
          滞后标：{lag["滞后"] ? "投影滞后" : "投影已齐"} ·
          投影水位 {lag["投影水位"]} / 册面水位 {lag["册面水位"]} ·
          半截态 {lag["半截态"] ? "是" : "否"}
        </div>
      )}

      <div className="vpt-grid">
        <Card title="听册面臂" arm="听册面臂" />
        <Card title="听投影臂" arm="听投影臂" />
      </div>

      <h3>真源分叉断言（同一拧花，两臂对外结论相反可核）</h3>
      <table>
        <thead><tr><th>对象</th><th>听册面结论</th><th>听投影结论</th><th>相反可核</th></tr></thead>
        <tbody>
          {(dual?.["真源分叉断言"] || []).length === 0 && (
            <tr><td colSpan="4" className="vpt-ok">当前无分叉，两臂收敛</td></tr>
          )}
          {dual?.["真源分叉断言"].map((a) => (
            <tr key={a["对象"]}>
              <td className="mono">{a["对象"]}</td>
              <td><span className="pill">{a["听册面结论"]}</span></td>
              <td><span className="pill bad">{a["听投影结论"]}</span></td>
              <td>{a["相反可核"] ? "是" : "否"}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h3>刷新回执（刷成功 / 册面未变 / 半截回滚 三态分账）</h3>
      <table>
        <thead><tr><th>序</th><th>结果</th><th>钉住水位</th><th>对齐水位</th><th>变更行</th><th>失败步</th><th>说明</th></tr></thead>
        <tbody>
          {receipts.slice().reverse().map((r) => (
            <tr key={r.id}>
              <td className="mono">{r.seq}</td>
              <td><span className={"pill" + (r.result === "半截回滚" ? " bad" : "")}>{r.result}</span></td>
              <td className="mono">{r.pin_head}</td>
              <td className="mono">{r.applied_head ?? "-"}</td>
              <td className="mono">{r.changed_rows}</td>
              <td>{r.failed_step ?? "-"}</td>
              <td>{r.detail}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
