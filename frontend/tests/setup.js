// Node 25+ 自带实验性的全局 localStorage(getter)，没有 --localstorage-file 时是 undefined。
// vitest 的 jsdom 环境把 jsdom 的 window 属性往 globalThis 上拷时会跳过"已经存在"的键，
// 于是 Node 那个 undefined getter 留了下来，window.localStorage 也跟着变成 undefined
// （此时 window === globalThis）。api-session.test.js 之类裸用 localStorage 的用例
// 就在 beforeEach 报 setItem of undefined —— 本机新 Node 一片红，CI 的 Node 22 不受影响。
// 这里在它确实缺失时补一个内存版 Storage，行为对齐 Web Storage 够测试用。
class MemoryStorage {
  #map = new Map();

  get length() {
    return this.#map.size;
  }

  key(index) {
    const keys = [...this.#map.keys()];
    return index >= 0 && index < keys.length ? keys[index] : null;
  }

  getItem(key) {
    const k = String(key);
    return this.#map.has(k) ? this.#map.get(k) : null;
  }

  setItem(key, value) {
    this.#map.set(String(key), String(value));
  }

  removeItem(key) {
    this.#map.delete(String(key));
  }

  clear() {
    this.#map.clear();
  }
}

try {
  if (typeof globalThis.localStorage === 'undefined') {
    Object.defineProperty(globalThis, 'localStorage', {
      value: new MemoryStorage(),
      configurable: true,
      writable: true,
    });
  }
} catch {
  // 不可配置就算了：Node 22（CI）本来就有 jsdom 的 localStorage。
}
