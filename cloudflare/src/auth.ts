import { betterAuth } from "better-auth";
import { drizzleAdapter } from "better-auth/adapters/drizzle";
import { drizzle } from "drizzle-orm/d1";
import * as schema from "./db/schema";

export interface Env {
  DB: D1Database;
  BOOKS: R2Bucket;
  ASSETS?: Fetcher;
  BETTER_AUTH_SECRET: string;
  BETTER_AUTH_URL: string;
  /** Public self-registration is OFF unless this is exactly "true". */
  ALLOW_SIGNUP?: string;
}

/**
 * Better Auth instance for the native Cloudflare deployment.
 *
 * One deployment serves one or many users: every app table is scoped by
 * user_id, and routes must derive the user from the session (never from
 * client-supplied ids). Email/password is enabled out of the box; add
 * OAuth providers (Google, GitHub, ...) in `socialProviders` when ready.
 */
const SESSION_TTL_SEC = 60 * 60 * 24 * 30;
const SESSION_UPDATE_AGE_SEC = 60 * 60 * 24;

export function createAuth(env: Env) {
  const db = drizzle(env.DB);
  return betterAuth({
    appName: "BookBridge",
    secret: env.BETTER_AUTH_SECRET,
    baseURL: env.BETTER_AUTH_URL,
    database: drizzleAdapter(db, {
      provider: "sqlite",
      schema,
    }),
    emailAndPassword: {
      enabled: true,
      requireEmailVerification: false,
      // Closed by default: the owner creates accounts (or flips
      // ALLOW_SIGNUP=true for self-service deployments behind Access/WAF).
      disableSignUp: env.ALLOW_SIGNUP !== "true",
    },
    rateLimit: {
      enabled: true,
      window: 60,
      max: 100,
      customRules: {
        "/sign-up/email": { window: 60, max: 5 },
        "/sign-in/email": { window: 60, max: 10 },
      },
    },
    session: {
      expiresIn: SESSION_TTL_SEC,
      updateAge: SESSION_UPDATE_AGE_SEC,
    },
    trustedOrigins: [env.BETTER_AUTH_URL],
  });
}

export type Auth = ReturnType<typeof createAuth>;

// One Better Auth (and Drizzle) instance per isolate/env instead of
// rebuilding both on every call site of every request.
const cache = new WeakMap<Env, Auth>();
export function getAuth(env: Env): Auth {
  let auth = cache.get(env);
  if (!auth) {
    auth = createAuth(env);
    cache.set(env, auth);
  }
  return auth;
}
