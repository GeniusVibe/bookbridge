import { betterAuth } from "better-auth";
import { drizzleAdapter } from "better-auth/adapters/drizzle";
import { drizzle } from "drizzle-orm/d1";
import { emailOTP } from "better-auth/plugins";
import * as schema from "./db/schema";
import {
  sendDeleteAccountMail,
  sendOtpMail,
  sendResetPasswordMail,
  type MailEnv,
} from "./email";

export interface Env extends MailEnv {
  DB: D1Database;
  BOOKS: R2Bucket;
  ASSETS?: Fetcher;
  BETTER_AUTH_SECRET: string;
  BETTER_AUTH_URL: string;
  /** Public self-registration is OFF unless this is exactly "true". */
  ALLOW_SIGNUP?: string;
  /** Set "true" to block password sign-in until the email is verified (OTP or Google). */
  REQUIRE_EMAIL_VERIFICATION?: string;
  /** Google OAuth credentials (Workers secret). Google sign-in stays off until both are set. */
  GOOGLE_CLIENT_ID?: string;
  GOOGLE_CLIENT_SECRET?: string;
  /** Per-user R2 storage quota in bytes (default 2 GiB). */
  MAX_USER_STORAGE_BYTES?: string;
}

/**
 * Better Auth instance for the native Cloudflare deployment.
 *
 * One deployment serves one or many users: every app table is scoped by
 * user_id, and routes must derive the user from the session (never from
 * client-supplied ids). Sign-in methods: email + password, one-time code
 * from the inbox (emailOTP plugin), and Google when GOOGLE_CLIENT_ID /
 * GOOGLE_CLIENT_SECRET secrets are set. Every message — verification,
 * reset links and OTP codes — goes out through the Cloudflare Email
 * Service binding (see email.ts); no other mail provider is involved.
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
    // Google is opt-in via secrets: without them the provider is simply
    // absent and the cabinet hides the button (see /api/cabinet/config).
    socialProviders: env.GOOGLE_CLIENT_ID && env.GOOGLE_CLIENT_SECRET
      ? {
          google: {
            clientId: env.GOOGLE_CLIENT_ID,
            clientSecret: env.GOOGLE_CLIENT_SECRET,
            prompt: "select_account",
          },
        }
      : undefined,
    account: {
      // A Google sign-in whose verified email already belongs to a
      // password account links to it instead of creating a second user.
      accountLinking: { enabled: true, trustedProviders: ["google"] },
    },
    emailAndPassword: {
      enabled: true,
      minPasswordLength: 12,
      maxPasswordLength: 128,
      // Off by default so a first self-hosted run is not locked out before
      // the sending domain is onboarded; set REQUIRE_EMAIL_VERIFICATION=
      // true in production once mail delivery is verified end to end.
      requireEmailVerification: env.REQUIRE_EMAIL_VERIFICATION === "true",
      // Closed by default: the owner creates accounts (or flips
      // ALLOW_SIGNUP=true for self-service deployments behind Access/WAF).
      disableSignUp: env.ALLOW_SIGNUP !== "true",
      sendResetPassword: async ({ user, url }) => {
        await sendResetPasswordMail(env, { to: user.email, url });
      },
    },
    emailVerification: {
      // No sendVerificationEmail here on purpose: the emailOTP override
      // below supplies it, and an explicit callback would win over the
      // plugin and silently switch verification back to links. With the
      // override, sendOnSignUp emails a one-time code instead of a link.
      sendOnSignUp: true,
      autoSignInAfterVerification: true,
    },
    advanced: {
      // On Cloudflare the client IP arrives in cf-connecting-ip; without
      // this Better Auth rate-limits every visitor into one shared bucket.
      ipAddress: { ipAddressHeaders: ["cf-connecting-ip"] },
    },
    user: {
      deleteUser: {
        enabled: true,
        // Deletion only proceeds after the confirmation link in the inbox
        // is clicked; the cabinet request alone never deletes anything.
        sendDeleteAccountVerification: async ({ user, url }) => {
          await sendDeleteAccountMail(env, { to: user.email, url });
        },
      },
      // Email change runs only through the emailOTP flow below (code to
      // the new address): the core link flow shares sendVerificationEmail,
      // which the OTP override turns into a code sender, so enabling both
      // would send codes where links are expected. One path, in the cabinet.
    },
    plugins: [
      emailOTP({
        sendVerificationOTP: async ({ email, otp, type }) => {
          await sendOtpMail(env, { email, otp, type });
        },
        overrideDefaultEmailVerification: true,
        sendVerificationOnSignUp: true,
        disableSignUp: env.ALLOW_SIGNUP !== "true",
        expiresIn: 600,
        otpLength: 6,
        allowedAttempts: 5,
        storeOTP: "hashed",
        // The plugin default of 3/min per path also counts legitimate
        // send+verify pairs behind shared NATs; per-path customRules in
        // rateLimit below stay stricter for code-sending routes, and
        // allowedAttempts caps guesses per issued code.
        rateLimit: { window: 60, max: 10 },
        changeEmail: { enabled: true },
      }),
    ],
    rateLimit: {
      enabled: true,
      window: 60,
      max: 100,
      customRules: {
        "/sign-up/email": { window: 60, max: 5 },
        "/sign-in/email": { window: 60, max: 10 },
        "/email-otp/send-verification-otp": { window: 60, max: 5 },
        "/sign-in/email-otp": { window: 60, max: 10 },
        "/email-otp/request-password-reset": { window: 60, max: 5 },
        "/request-password-reset": { window: 60, max: 5 },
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
