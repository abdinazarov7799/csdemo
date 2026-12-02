// Steam bot session + CS2 Game Coordinator access (node-steam-user + node-globaloffensive).
//
// Design (see server/docs/steam-import.md):
//  * lazy: logs on only when a share code needs resolving, logs off after IDLE_LOGOFF_MS;
//  * one GC request at a time, at most one every GC_MIN_INTERVAL_MS (GC rate limits);
//  * refresh token persisted in STATE_DIR so Steam Guard is needed only once;
//  * Steam Guard: TOTP from STEAM_BOT_SHARED_SECRET, or a code submitted via POST /v1/steam-guard.
import fs from 'node:fs';
import path from 'node:path';
import SteamUser from 'steam-user';
import GlobalOffensive from 'globaloffensive';
import SteamTotp from 'steam-totp';
import { summarizeMatch, decodeShareCode } from './match.js';

const CS2_APP_ID = 730;

export class GcError extends Error {
  constructor(code, message, status = 502) {
    super(message);
    this.code = code;
    this.status = status;
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms).unref?.());

function withTimeout(promise, ms, code, what) {
  let timer;
  return Promise.race([
    promise,
    new Promise((_, reject) => {
      timer = setTimeout(() => reject(new GcError(code, `timed out after ${ms} ms: ${what}`, 504)), ms);
    }),
  ]).finally(() => clearTimeout(timer));
}

export class GcService {
  constructor(env = process.env, log = console) {
    this.username = env.STEAM_BOT_USERNAME || '';
    this.password = env.STEAM_BOT_PASSWORD || '';
    this.sharedSecret = env.STEAM_BOT_SHARED_SECRET || '';
    this.stateDir = env.STATE_DIR || '/state';
    this.idleMs = Number(env.IDLE_LOGOFF_MS || 5 * 60_000);
    this.minIntervalMs = Number(env.GC_MIN_INTERVAL_MS || 2000);
    this.requestTimeoutMs = Number(env.GC_REQUEST_TIMEOUT_MS || 30_000);
    this.connectTimeoutMs = Number(env.GC_CONNECT_TIMEOUT_MS || 60_000);
    this.log = log;
    this.state = this.configured ? 'idle' : 'not_configured';
    this.lastError = null;
    this.user = null;
    this.csgo = null;
    this.pending = new Map(); // matchid -> resolve fn
    this.chain = Promise.resolve();
    this.lastRequestAt = 0;
    this.idleTimer = null;
    this.guardCallback = null;
  }

  get configured() {
    return Boolean(this.username && (this.password || this.#readRefreshToken()));
  }

  status() {
    return {
      ok: true,
      configured: this.configured,
      state: this.configured ? this.state : 'not_configured',
      error: this.lastError,
      bot: this.username ? this.username.replace(/^(.).*(.)$/, '$1***$2') : null,
    };
  }

  #tokenPath() {
    return path.join(this.stateDir, `refresh-token-${this.username}`);
  }

  #readRefreshToken() {
    if (!this.username) return null;
    try {
      return fs.readFileSync(this.#tokenPath(), 'utf8').trim() || null;
    } catch {
      return null;
    }
  }

  #saveRefreshToken(token) {
    try {
      fs.mkdirSync(this.stateDir, { recursive: true });
      fs.writeFileSync(this.#tokenPath(), token, { mode: 0o600 });
    } catch (err) {
      this.log.warn(`could not persist refresh token: ${err.message}`);
    }
  }

  submitGuardCode(code) {
    if (!this.guardCallback) throw new GcError('no_guard_pending', 'no Steam Guard code is being requested', 409);
    const cb = this.guardCallback;
    this.guardCallback = null;
    this.state = 'connecting';
    cb(String(code).trim());
  }

  /** Queue a share-code resolution; requests are serialized and paced. */
  resolve(shareCode) {
    try {
      decodeShareCode(shareCode);
    } catch {
      return Promise.reject(new GcError('invalid_share_code', 'invalid share code', 400));
    }
    if (!this.configured) {
      return Promise.reject(
        new GcError('not_configured', 'set STEAM_BOT_USERNAME and STEAM_BOT_PASSWORD (bot account)', 503),
      );
    }
    const run = async () => {
      const wait = this.lastRequestAt + this.minIntervalMs - Date.now();
      if (wait > 0) await sleep(wait);
      try {
        await this.#ensureSession();
        return await this.#requestMatch(shareCode);
      } finally {
        this.lastRequestAt = Date.now();
        this.#armIdleTimer();
      }
    };
    const p = this.chain.then(run, run);
    this.chain = p.catch(() => {});
    return p;
  }

  async #ensureSession() {
    if (this.state === 'ready' && this.csgo?.haveGCSession) return;
    this.#teardown();
    this.state = 'connecting';
    const user = new SteamUser({ autoRelogin: false, renewRefreshTokens: true });
    const csgo = new GlobalOffensive(user);
    this.user = user;
    this.csgo = csgo;

    user.on('refreshToken', (t) => this.#saveRefreshToken(t));
    user.on('steamGuard', (domain, callback, lastCodeWrong) => {
      if (this.sharedSecret && !lastCodeWrong) {
        callback(SteamTotp.generateAuthCode(this.sharedSecret));
        return;
      }
      this.state = 'steam_guard_required';
      this.lastError = `Steam Guard code required (${domain ? `e-mail ${domain}` : 'mobile app'})${
        lastCodeWrong ? ': last code was wrong' : ''
      }; submit it with: docker compose exec steam-gc node src/cli.js guard <CODE>`;
      this.log.warn(this.lastError);
      this.guardCallback = callback;
    });
    user.on('error', (err) => {
      this.lastError = `Steam error: ${err.message}`;
      this.log.error(this.lastError);
      this.state = 'error';
      if (/InvalidPassword|AccessDenied|Expired|Revoked/i.test(err.message) && this.#readRefreshToken()) {
        try {
          fs.unlinkSync(this.#tokenPath());
        } catch {
          /* ignore */
        }
      }
    });
    csgo.on('matchList', (matches) => {
      for (const m of matches ?? []) {
        const cb = this.pending.get(String(m.matchid));
        if (cb) {
          this.pending.delete(String(m.matchid));
          cb(m);
        }
      }
    });
    csgo.on('disconnectedFromGC', () => {
      if (this.state === 'ready') this.state = 'connecting';
    });

    const loggedOn = new Promise((resolve, reject) => {
      user.once('loggedOn', resolve);
      user.once('error', reject);
    });
    const refreshToken = this.#readRefreshToken();
    if (refreshToken) {
      user.logOn({ refreshToken });
    } else {
      user.logOn({
        accountName: this.username,
        password: this.password,
        twoFactorCode: this.sharedSecret ? SteamTotp.generateAuthCode(this.sharedSecret) : undefined,
      });
    }
    // Time spent waiting for a human Steam Guard code does not count.
    let settled = false;
    const deadline = (async () => {
      for (;;) {
        await sleep(this.connectTimeoutMs);
        if (settled) return;
        if (this.state !== 'steam_guard_required') throw new GcError('timeout', 'Steam logon timed out', 504);
      }
    })();
    try {
      await Promise.race([loggedOn, deadline]);
      settled = true;
    } catch (err) {
      settled = true;
      this.#teardown();
      this.state = 'error';
      if (err instanceof GcError) throw err;
      throw new GcError('steam_logon_failed', `Steam logon failed: ${err.message}`, 502);
    }
    this.log.info('steam bot logged on');
    // Idempotent: a fresh bot account gets the free CS2 license here.
    try {
      await user.requestFreeLicense([CS2_APP_ID]);
    } catch (err) {
      this.log.warn(`requestFreeLicense: ${err.message}`);
    }
    const connected = new Promise((resolve) => csgo.once('connectedToGC', resolve));
    user.gamesPlayed([CS2_APP_ID]);
    await withTimeout(connected, this.connectTimeoutMs, 'gc_timeout', 'CS2 Game Coordinator session');
    this.state = 'ready';
    this.lastError = null;
    this.log.info('connected to CS2 Game Coordinator');
  }

  async #requestMatch(shareCode) {
    const { matchId } = decodeShareCode(shareCode);
    const got = new Promise((resolve) => this.pending.set(matchId, resolve));
    this.csgo.requestGame(shareCode);
    try {
      const match = await withTimeout(got, this.requestTimeoutMs, 'match_not_found',
        `no match info from the Game Coordinator for ${shareCode}`);
      return summarizeMatch(match, shareCode);
    } finally {
      this.pending.delete(matchId);
    }
  }

  #armIdleTimer() {
    clearTimeout(this.idleTimer);
    this.idleTimer = setTimeout(() => {
      this.log.info('idle: leaving CS2 and logging off');
      this.#teardown();
      this.state = 'idle';
    }, this.idleMs);
    this.idleTimer.unref?.();
  }

  #teardown() {
    clearTimeout(this.idleTimer);
    if (this.user) {
      try {
        this.user.gamesPlayed([]);
        this.user.logOff();
      } catch {
        /* ignore */
      }
      this.user.removeAllListeners();
    }
    this.user = null;
    this.csgo = null;
    this.guardCallback = null;
  }

  close() {
    this.#teardown();
  }
}
