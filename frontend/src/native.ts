// Bridge to the desktop window's native file dialogs (pywebview).
// In a plain browser (development) we fall back to typing a path.

interface NativeApi {
  pick_folder(): Promise<string | null>;
  pick_files(): Promise<string[] | null>;
  pick_model_file(): Promise<string | null>;
  family_sign_in(address: string): Promise<SignInResult>;
}

export interface SignInResult {
  ok: boolean;
  site?: { host: string; title: string; email: string };
  error?: string | null; // null: they closed the window
}

declare global {
  interface Window {
    pywebview?: { api: NativeApi };
  }
}

let nativePromise: Promise<NativeApi | null> | null = null;

function getNative(): Promise<NativeApi | null> {
  if (window.pywebview?.api) return Promise.resolve(window.pywebview.api);
  if (!nativePromise) {
    nativePromise = new Promise((resolve) => {
      const timer = window.setTimeout(() => resolve(null), 1500);
      window.addEventListener(
        "pywebviewready",
        () => {
          window.clearTimeout(timer);
          resolve(window.pywebview?.api ?? null);
        },
        { once: true },
      );
    });
  }
  return nativePromise;
}

export async function pickFolder(): Promise<string | null> {
  const native = await getNative();
  if (native) return (await native.pick_folder()) ?? null;
  const typed = window.prompt("Developer mode: type a full folder path");
  return typed?.trim() || null;
}

/** Sign in to a family website in a window of its own. */
export async function familySignIn(address: string): Promise<SignInResult> {
  const native = await getNative();
  if (!native) return { ok: false, error: "Signing in needs the desktop app's own window." };
  try {
    return await native.family_sign_in(address);
  } catch {
    return { ok: false, error: "The sign-in window didn't work. Please try again." };
  }
}

export async function pickModelFile(): Promise<string | null> {
  const native = await getNative();
  if (native) return (await native.pick_model_file()) ?? null;
  const typed = window.prompt("Developer mode: type the full path of the model file");
  return typed?.trim() || null;
}

export async function pickFiles(): Promise<string[] | null> {
  const native = await getNative();
  if (native) {
    const files = await native.pick_files();
    return files && files.length ? files : null;
  }
  const typed = window.prompt("Developer mode: type full file paths, separated by |");
  const files = typed?.split("|").map((s) => s.trim()).filter(Boolean) ?? [];
  return files.length ? files : null;
}
