import { create } from "zustand";
import { api, onUnauthorized, setAccess } from "../lib/api";
import type { User } from "../types/api";

type Auth = {
  token: string | null;
  user: User | null;
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
  renew: (token: string, signal: AbortSignal) => Promise<void>;
};
export const useAuthStore = create<Auth>((set, get) => ({
  token: null,
  user: null,
  async login(username, password) {
    const { data } = await api.post<{ access_token: string }>("/auth/login", {
      username,
      password,
    });
    setAccess(data.access_token);
    try {
      const { data: user } = await api.get<User>("/auth/me");
      set({ token: data.access_token, user });
    } catch (error) {
      setAccess(null);
      throw error;
    }
  },
  async renew(token, signal) {
    if (get().token !== token) return;
    const { data } = await api.post<{ access_token: string }>(
      "/auth/renew",
      undefined,
      { signal },
    );
    if (signal.aborted || get().token !== token) return;
    setAccess(data.access_token);
    set({ token: data.access_token });
  },
  logout() {
    setAccess(null);
    set({ token: null, user: null });
  },
}));
onUnauthorized(() => useAuthStore.getState().logout());
