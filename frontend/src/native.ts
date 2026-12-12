// Bridge to the desktop window's native file dialogs (pywebview).
// In a plain browser (development) we fall back to typing a path.

interface NativeApi {
  pick_folder(): Promise<string | null>;
  pick_files(): Promise<string[] | null>;
  pick_model_file(): Promise<string | null>;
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
