import { betterAuth } from "better-auth";
import { drizzleAdapter } from "better-auth/adapters/drizzle";
import { drizzle } from "drizzle-orm/d1";
import * as schema from "./db/schema";

export interface Env {
  DB: D1Database;
  BOOKS: R2Bucket;
  BETTER_AUTH_SECRET: string;
  BETTER_AUTH_URL: string;
}

/**
 * Better Auth instance for the native Cloudflare deployment.
 *
 * One deployment serves one or many users: every app table is scoped by
 * user_id, and routes must derive the user from the session (never from
 * client-supplied ids). Email/password is enabled out of the box; add
 * OAuth providers (Google, GitHub, ...) in `socialProviders` when ready.
 */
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
    },
    session: {
      expiresIn: 60 * 60 * 24 * 30, // 30 days
      updateAge: 60 * 60 * 24, // refresh daily
    },
    trustedOrigins: [env.BETTER_AUTH_URL],
  });
}

export type Auth = ReturnType<typeof createAuth>;
