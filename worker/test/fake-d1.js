// Минимальная замена D1 на node:sqlite: тесты гоняют настоящий SQL из миграций,
// а не моки, — так ловятся опечатки в запросах и ON CONFLICT.
import { readFileSync, readdirSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";

class Stmt {
  constructor(db, sql, params = []) {
    this.db = db;
    this.sql = sql;
    this.params = params;
  }
  bind(...params) {
    return new Stmt(this.db, this.sql, params);
  }
  _p() {
    // D1 нумерует ?1, ?2…; node:sqlite принимает те же позиционные параметры
    return this.db.prepare(this.sql);
  }
  async run() {
    const info = this._p().run(...this.params);
    return { success: true, meta: { changes: info.changes } };
  }
  async all() {
    return { results: this._p().all(...this.params) };
  }
  async first() {
    return this._p().get(...this.params) ?? null;
  }
}

export function fakeD1() {
  const db = new DatabaseSync(":memory:");
  const dir = new URL("../migrations/", import.meta.url);
  for (const f of readdirSync(dir).sort()) db.exec(readFileSync(new URL(f, dir), "utf8"));
  return {
    raw: db,
    prepare: (sql) => new Stmt(db, sql),
    async batch(stmts) {
      // D1 выполняет batch одной транзакцией
      db.exec("BEGIN");
      try {
        const out = [];
        for (const s of stmts) out.push(/^\s*select/i.test(s.sql) ? await s.all() : await s.run());
        db.exec("COMMIT");
        return out;
      } catch (e) {
        db.exec("ROLLBACK");
        throw e;
      }
    },
  };
}
