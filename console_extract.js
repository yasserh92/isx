// الأمر اليدوي الأصلي (الطريقة التي رفعتَها): افتح صفحة الشركة مثل https://iraqsm.com/c/BNOI
// انتظر ظهور الرسم واختر «الكل» ثم F12 → Console والصق الأمر. سيُنزَّل ملف BNOI-historical-data.json
// ضع الملف في مجلد history ثم شغّل run.bat — يستورده البرنامج تلقائياً.
(async () => {
  const symbol = location.pathname.match(/\/c\/([^/]+)/)?.[1] || "UNKNOWN";
  const found = [];
  const seen = new WeakSet();

  function scan(obj, path, depth = 0) {
    if (!obj || typeof obj !== "object" || depth > 18) return;
    if (seen.has(obj)) return;
    seen.add(obj);

    if (Array.isArray(obj)) {
      if (
        obj.length &&
        obj.slice(0, Math.min(obj.length, 20)).filter(
          x => x && typeof x === "object" &&
          ["date", "open", "high", "low", "close", "volume"]
            .every(k => k in x)
        ).length >= Math.min(obj.length, 20) * 0.8
      ) {
        found.push({
          path,
          data: obj,
          score: obj.length + (path.toLowerCase().includes("bars") ? 1000000 : 0)
        });
      }

      obj.forEach((v, i) => scan(v, `${path}[${i}]`, depth + 1));
      return;
    }

    for (const [k, v] of Object.entries(obj)) {
      scan(v, `${path}.${k}`, depth + 1);
    }
  }

  for (const el of document.querySelectorAll("*")) {
    for (const key of Object.keys(el)) {
      if (key.startsWith("__reactProps$")) {
        scan(el[key], "ReactProps");
      }

      if (key.startsWith("__reactFiber$")) {
        let fiber = el[key];
        const fiberSeen = new Set();

        while (fiber && !fiberSeen.has(fiber)) {
          fiberSeen.add(fiber);
          scan(fiber.memoizedProps, "Fiber.props");
          scan(fiber.memoizedState, "Fiber.state");
          fiber = fiber.return;
        }
      }
    }
  }

  found.sort((a, b) => b.score - a.score);

  if (!found.length) {
    console.error("لم يتم العثور على مصفوفة OHLCV الأصلية. تأكد من تحميل الرسم بالكامل.");
    return;
  }

  const selected = found[0];
  const data = selected.data;

  const payload = {
    metadata: {
      ticker: symbol,
      source: location.href,
      extracted_at: new Date().toISOString(),
      extraction_method: "React Props / Fiber",
      source_array: selected.path,
      record_count: data.length,
      first_date: data[0]?.date ?? null,
      last_date: data[data.length - 1]?.date ?? null,
      fields: Object.keys(data[0] || {})
    },
    data
  };

  const json = JSON.stringify(payload, null, 2);
  const blob = new Blob([json], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");

  a.href = url;
  a.download = `${symbol}-historical-data.json`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 3000);

  console.log("اكتمل استخراج التاريخ السعري:", payload.metadata);
  console.log("عدد السجلات:", data.length);

  return payload.metadata;
})();
