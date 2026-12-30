/**
 * API client for CutCosts backend
 */

import { rememberPage } from "@/lib/returnTo";
import type {
  AWSRoleConnectionStart,
  AWSRoleUpdate,
  AzureConnectionStart,
  AuthTokens,
  CloudAccount,
  CloudAccountCreate,
  LoginRequest,
  OrphanResource,
  OrphanResourceStats,
  OrphanResourceUpdate,
  RegisterRequest,
  ResourceFilters,
  Scan,
  ScanCreate,
  ScanFilters,
  ScanProgress,
  ScanSummary,
  ScanWithResources,
  User,
} from "@/types";
import { useLoadFailureStore } from "@/stores/useLoadFailureStore";
import { findingsQuery } from "@/lib/findings";
import { attachmentName } from "@/lib/reports";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

class APIError extends Error {
  constructor(
    public status: number,
    message: string
  ) {
    super(message);
    this.name = "APIError";
  }
}

/**
 * Get auth token from localStorage
 */
function getAuthToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem("access_token");
}

/**
 * Set auth tokens in localStorage
 */
function setAuthTokens(tokens: AuthTokens): void {
  if (typeof window === "undefined") return;
  localStorage.setItem("access_token", tokens.access_token);
  localStorage.setItem("refresh_token", tokens.refresh_token);
}

/**
 * Clear auth tokens from localStorage
 */
function clearAuthTokens(): void {
  if (typeof window === "undefined") return;
  localStorage.removeItem("access_token");
  localStorage.removeItem("refresh_token");
}

/**
 * Shared refresh promise to prevent concurrent token refresh calls (mutex).
 * Exported so ensureValidToken() can share the same mutex.
 */
let refreshPromise: Promise<AuthTokens> | null = null;

function performTokenRefresh(): Promise<AuthTokens> {
  if (!refreshPromise) {
    refreshPromise = authAPI.refreshToken().finally(() => {
      refreshPromise = null;
    });
  }
  return refreshPromise;
}

function buildHeaders(
  options: RequestInit,
  token: string | null
): Record<string, string> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string>),
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  return headers;
}

const RETRY_DELAYS_MS = [1000, 3000];

/**
 * Fetch, waiting and retrying when the server says "too many requests". Reads
 * only: replaying a write could run it twice.
 */
async function fetchPatiently(url: string, init: RequestInit): Promise<Response> {
  const isRead = !init.method || init.method === "GET";
  let response = await fetch(url, init);
  for (const delay of isRead ? RETRY_DELAYS_MS : []) {
    if (response.status !== 429) break;
    // Spread out, so the calls of one screen do not all come back together.
    await new Promise((resolve) => setTimeout(resolve, delay * (0.75 + Math.random() / 2)));
    response = await fetch(url, init);
  }
  if (isRead && (response.status === 429 || response.status >= 500)) {
    useLoadFailureStore.getState().report();
  }
  return response;
}

/**
 * Generic fetch wrapper with auth and error handling
 */
async function fetchAPI<T>(
  endpoint: string,
  options: RequestInit = {}
): Promise<T> {
  const response = await fetchPatiently(`${API_URL}${endpoint}`, {
    ...options,
    headers: buildHeaders(options, getAuthToken()),
  });

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "Unknown error" }));
    const apiError = new APIError(response.status, error.detail || "API Error");

    // On 401, attempt token refresh + retry (unless this is already a refresh call)
    if (response.status === 401 && !endpoint.includes("/auth/refresh")) {
      try {
        await performTokenRefresh();
      } catch {
        // Refresh failed — clear tokens and redirect to login
        clearAuthTokens();
        if (typeof window !== "undefined") {
          rememberPage();
          window.location.href = "/auth/login";
        }
        throw apiError;
      }

      // Retry the original request with the new token (errors propagate normally)
      const retryResponse = await fetchPatiently(`${API_URL}${endpoint}`, {
        ...options,
        headers: buildHeaders(options, getAuthToken()),
      });

      if (!retryResponse.ok) {
        const retryError = await retryResponse.json().catch(() => ({ detail: "Unknown error" }));
        throw new APIError(retryResponse.status, retryError.detail || "API Error");
      }

      if (retryResponse.status === 204) return undefined as T;
      return retryResponse.json();
    }

    // Capture API errors in Sentry (except 401/403 which are normal auth errors)
    if (typeof window !== "undefined" && response.status !== 401 && response.status !== 403) {
      try {
        const Sentry = await import("@sentry/nextjs");
        Sentry.captureException(apiError, {
          tags: {
            api_endpoint: endpoint,
            http_status: response.status,
          },
          extra: {
            error_detail: error.detail,
            request_method: options.method || "GET",
          },
        });
      } catch (e) {
        // Don't fail if Sentry capture fails
        console.error("Failed to capture error in Sentry:", e);
      }
    }

    throw apiError;
  }

  // Handle 204 No Content
  if (response.status === 204) {
    return undefined as T;
  }

  return response.json();
}

/**
 * Authentication API
 */
export const authAPI = {
  async register(data: RegisterRequest): Promise<User> {
    return fetchAPI<User>("/api/v1/auth/register", {
      method: "POST",
      body: JSON.stringify(data),
    });
  },

  async login(data: LoginRequest): Promise<AuthTokens> {
    const formData = new URLSearchParams();
    formData.append("username", data.username);
    formData.append("password", data.password);
    if (data.remember_me !== undefined) {
      formData.append("remember_me", data.remember_me.toString());
    }

    const response = await fetch(`${API_URL}/api/v1/auth/login`, {
      method: "POST",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
      },
      body: formData,
    });

    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: "Login failed" }));
      throw new APIError(response.status, error.detail || "Login failed");
    }

    const tokens = await response.json();
    setAuthTokens(tokens);
    return tokens;
  },

  async getCurrentUser(): Promise<User> {
    return fetchAPI<User>("/api/v1/auth/me");
  },

  async confirmEmailChange(token: string): Promise<void> {
    return fetchAPI("/api/v1/auth/me/email/confirm", {
      method: "POST",
      body: JSON.stringify({ token }),
    });
  },

  /** The plain email at the end of each scan. */
  async setScanEmails(enabled: boolean): Promise<User> {
    return fetchAPI<User>("/api/v1/auth/me", {
      method: "PATCH",
      body: JSON.stringify({ email_scan_notifications: enabled }),
    });
  },

  async refreshToken(): Promise<AuthTokens> {
    const refreshToken = localStorage.getItem("refresh_token");
    if (!refreshToken) {
      throw new Error("No refresh token available");
    }

    const response = await fetch(`${API_URL}/api/v1/auth/refresh`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ refresh_token: refreshToken }),
    });

    if (!response.ok) {
      clearAuthTokens();
      throw new APIError(response.status, "Token refresh failed");
    }

    const tokens = await response.json();
    setAuthTokens(tokens);
    return tokens;
  },

  logout(): void {
    clearAuthTokens();
  },

  googleLogin(): void {
    const apiUrl = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
    window.location.href = `${apiUrl}/api/v1/auth/google/login`;
  },

  async verifyEmail(token: string): Promise<{ message: string }> {
    return fetchAPI<{ message: string }>(`/api/v1/auth/verify-email/${token}`);
  },

  async resendVerificationEmail(email: string): Promise<{ message: string }> {
    const formData = new URLSearchParams();
    formData.append("email", email);

    return fetchAPI<{ message: string }>("/api/v1/auth/resend-verification", {
      method: "POST",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
      },
      body: formData,
    });
  },

  async forgotPassword(email: string): Promise<{ message: string }> {
    return fetchAPI<{ message: string }>("/api/v1/auth/forgot-password", {
      method: "POST",
      body: JSON.stringify({ email }),
    });
  },

  async resetPassword(token: string, newPassword: string): Promise<{ message: string }> {
    return fetchAPI<{ message: string }>("/api/v1/auth/reset-password", {
      method: "POST",
      body: JSON.stringify({ token, new_password: newPassword }),
    });
  },

  async changePassword(currentPassword: string, newPassword: string): Promise<{ message: string }> {
    return fetchAPI<{ message: string }>("/api/v1/auth/change-password", {
      method: "POST",
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    });
  },
};

/**
 * Cloud Accounts API
 */
export const accountsAPI = {
  async list(): Promise<CloudAccount[]> {
    return fetchAPI<CloudAccount[]>("/api/v1/accounts/");
  },

  async get(id: string): Promise<CloudAccount> {
    return fetchAPI<CloudAccount>(`/api/v1/accounts/${id}`);
  },

  async create(data: CloudAccountCreate): Promise<CloudAccount> {
    return fetchAPI<CloudAccount>("/api/v1/accounts/", {
      method: "POST",
      body: JSON.stringify(data),
    });
  },

  async update(id: string, data: Partial<CloudAccountCreate>): Promise<CloudAccount> {
    return fetchAPI<CloudAccount>(`/api/v1/accounts/${id}`, {
      method: "PATCH",
      body: JSON.stringify(data),
    });
  },

  async delete(id: string): Promise<void> {
    return fetchAPI<void>(`/api/v1/accounts/${id}`, {
      method: "DELETE",
    });
  },

  async validate(id: string): Promise<any> {
    return fetchAPI<any>(`/api/v1/accounts/${id}/validate`, {
      method: "POST",
    });
  },

  /** V0-04: start an AWS connection by role. No key is sent. */
  async startAwsRole(data: {
    aws_account_id: string;
    account_name: string;
    regions?: string[];
  }): Promise<AWSRoleConnectionStart> {
    return fetchAPI<AWSRoleConnectionStart>("/api/v1/accounts/aws/role", {
      method: "POST",
      body: JSON.stringify(data),
    });
  },

  async verifyAwsRole(id: string, roleArn?: string): Promise<CloudAccount> {
    return fetchAPI<CloudAccount>(`/api/v1/accounts/${id}/aws/role/verify`, {
      method: "POST",
      body: roleArn ? JSON.stringify({ role_arn: roleArn }) : undefined,
    });
  },

  async awsRoleUpdate(id: string): Promise<AWSRoleUpdate> {
    return fetchAPI<AWSRoleUpdate>(`/api/v1/accounts/${id}/aws/role/update`);
  },

  async startAzure(data: {
    subscription_id: string;
    account_name: string;
    regions?: string[];
  }): Promise<AzureConnectionStart> {
    return fetchAPI<AzureConnectionStart>("/api/v1/accounts/azure/app", {
      method: "POST",
      body: JSON.stringify(data),
    });
  },

  async sendAzureConsent(data: { tenant: string; state: string }): Promise<AzureConnectionStart> {
    return fetchAPI<AzureConnectionStart>("/api/v1/accounts/azure/consent", {
      method: "POST",
      body: JSON.stringify(data),
    });
  },

  async verifyAzure(id: string): Promise<CloudAccount> {
    return fetchAPI<CloudAccount>(`/api/v1/accounts/${id}/azure/verify`, { method: "POST" });
  },

  async validateCredentials(data: CloudAccountCreate): Promise<{
    valid: boolean;
    provider: string;
    account_id?: string;
    subscription_id?: string;
    subscription_name?: string;
    message: string;
  }> {
    return fetchAPI(`/api/v1/accounts/validate-credentials`, {
      method: "POST",
      body: JSON.stringify(data),
    });
  },
};

/**
 * Scans API
 */
export const scansAPI = {
  async list(filters?: ScanFilters): Promise<Scan[]> {
    const params = new URLSearchParams();
    if (filters?.skip) params.append("skip", filters.skip.toString());
    if (filters?.limit) params.append("limit", filters.limit.toString());

    const query = params.toString() ? `?${params.toString()}` : "";
    return fetchAPI<Scan[]>(`/api/v1/scans/${query}`);
  },

  async get(id: string): Promise<ScanWithResources> {
    return fetchAPI<ScanWithResources>(`/api/v1/scans/${id}`);
  },

  async create(data: ScanCreate): Promise<Scan> {
    return fetchAPI<Scan>("/api/v1/scans/", {
      method: "POST",
      body: JSON.stringify(data),
    });
  },

  async getSummary(cloudAccountId?: string): Promise<ScanSummary> {
    const params = cloudAccountId
      ? `?cloud_account_id=${cloudAccountId}`
      : "";
    return fetchAPI<ScanSummary>(`/api/v1/scans/summary${params}`);
  },

  async listByAccount(accountId: string, filters?: ScanFilters): Promise<Scan[]> {
    const params = new URLSearchParams();
    if (filters?.skip) params.append("skip", filters.skip.toString());
    if (filters?.limit) params.append("limit", filters.limit.toString());

    const query = params.toString() ? `?${params.toString()}` : "";
    return fetchAPI<Scan[]>(`/api/v1/scans/account/${accountId}${query}`);
  },

  async delete(id: string): Promise<void> {
    return fetchAPI<void>(`/api/v1/scans/${id}`, {
      method: "DELETE",
    });
  },

  async deleteAll(): Promise<void> {
    return fetchAPI<void>("/api/v1/scans/", {
      method: "DELETE",
    });
  },

  async getProgress(id: string): Promise<ScanProgress> {
    return fetchAPI<ScanProgress>(`/api/v1/scans/${id}/progress`);
  },
};

/**
 * Orphan Resources API
 */
export const resourcesAPI = {
  async list(filters?: ResourceFilters): Promise<OrphanResource[]> {
    const params = new URLSearchParams();
    if (filters?.cloud_account_id) params.append("cloud_account_id", filters.cloud_account_id);
    if (filters?.status) params.append("status", filters.status);
    if (filters?.resource_type) params.append("resource_type", filters.resource_type);
    if (filters?.skip) params.append("skip", filters.skip.toString());
    if (filters?.limit) params.append("limit", filters.limit.toString());

    const query = params.toString() ? `?${params.toString()}` : "";
    return fetchAPI<OrphanResource[]>(`/api/v1/resources/${query}`);
  },

  async get(id: string): Promise<OrphanResource> {
    return fetchAPI<OrphanResource>(`/api/v1/resources/${id}`);
  },

  async update(id: string, data: OrphanResourceUpdate): Promise<OrphanResource> {
    return fetchAPI<OrphanResource>(`/api/v1/resources/${id}`, {
      method: "PATCH",
      body: JSON.stringify(data),
    });
  },

  async delete(id: string): Promise<void> {
    return fetchAPI<void>(`/api/v1/resources/${id}`, {
      method: "DELETE",
    });
  },

  async getStats(cloudAccountId?: string, status?: string): Promise<OrphanResourceStats> {
    const params = new URLSearchParams();
    if (cloudAccountId) params.append("cloud_account_id", cloudAccountId);
    if (status) params.append("status", status);

    const query = params.toString() ? `?${params.toString()}` : "";
    return fetchAPI<OrphanResourceStats>(`/api/v1/resources/stats${query}`);
  },

  async getTopCost(cloudAccountId?: string, limit: number = 10): Promise<OrphanResource[]> {
    const params = new URLSearchParams();
    if (cloudAccountId) params.append("cloud_account_id", cloudAccountId);
    params.append("limit", limit.toString());

    const query = params.toString() ? `?${params.toString()}` : "";
    return fetchAPI<OrphanResource[]>(`/api/v1/resources/top-cost${query}`);
  },
};

/**
 * Impact & Savings API
 */
export const impactAPI = {
  async getSummary(): Promise<any> {
    return fetchAPI<any>("/api/v1/impact/summary");
  },

  async getTimeline(period: "day" | "week" | "month" | "year" | "all" = "month"): Promise<any> {
    return fetchAPI<any>(`/api/v1/impact/timeline?period=${period}`);
  },

  async getAchievements(): Promise<any> {
    return fetchAPI<any>("/api/v1/impact/achievements");
  },

  async getQuickStats(): Promise<any> {
    return fetchAPI<any>("/api/v1/impact/quick-stats");
  },
};

/**
 * User Preferences API
 */
export const preferencesAPI = {
  async getOnboardingStatus(): Promise<import("@/types/onboarding").OnboardingStatus> {
    return fetchAPI<import("@/types/onboarding").OnboardingStatus>(
      "/api/v1/user-preferences/me/onboarding-status"
    );
  },

  async dismissOnboarding(): Promise<unknown> {
    return fetchAPI<unknown>("/api/v1/user-preferences/me/dismiss-onboarding", {
      method: "POST",
    });
  },
};

/**
 * Chat API (AI Assistant)
 */
export const chatAPI = {
  async listConversations(): Promise<import("@/types").ChatConversationListItem[]> {
    return fetchAPI<import("@/types").ChatConversationListItem[]>("/api/v1/chat/conversations");
  },

  async getConversation(id: string): Promise<import("@/types").ChatConversation> {
    return fetchAPI<import("@/types").ChatConversation>(`/api/v1/chat/conversations/${id}`);
  },

  async createConversation(title: string): Promise<import("@/types").ChatConversation> {
    return fetchAPI<import("@/types").ChatConversation>("/api/v1/chat/conversations", {
      method: "POST",
      body: JSON.stringify({ title }),
    });
  },

  async updateConversation(id: string, title: string): Promise<import("@/types").ChatConversation> {
    return fetchAPI<import("@/types").ChatConversation>(`/api/v1/chat/conversations/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ title }),
    });
  },

  async deleteConversation(id: string): Promise<void> {
    return fetchAPI<void>(`/api/v1/chat/conversations/${id}`, {
      method: "DELETE",
    });
  },

  /**
   * Stream a message using Server-Sent Events (SSE)
   */
  streamMessage(
    conversationId: string,
    message: string,
    onChunk: (chunk: string) => void,
    onComplete: () => void,
    onError: (error: Error) => void
  ): () => void {
    const token = getAuthToken();
    const url = `${API_URL}/api/v1/chat/conversations/${conversationId}/messages`;

    // Create request with SSE
    fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(token && { Authorization: `Bearer ${token}` }),
      },
      body: JSON.stringify({ content: message }),
    })
      .then(async (response) => {
        if (!response.ok) {
          const error = await response.json().catch(() => ({ detail: "Stream failed" }));
          throw new Error(error.detail || "Stream failed");
        }

        if (!response.body) {
          throw new Error("No response body");
        }

        const reader = response.body.getReader();
        const decoder = new TextDecoder();

        try {
          while (true) {
            const { done, value } = await reader.read();

            if (done) {
              onComplete();
              break;
            }

            // Decode chunk
            const chunk = decoder.decode(value, { stream: true });

            // Parse SSE format (lines starting with "data: ")
            const lines = chunk.split("\n");
            for (const line of lines) {
              if (line.startsWith("data: ")) {
                const data = line.substring(6).trim();

                // Handle different event types
                if (line.includes("event: message")) {
                  onChunk(data);
                } else if (line.includes("event: done")) {
                  onComplete();
                  return;
                } else if (line.includes("event: error")) {
                  onError(new Error(data));
                  return;
                } else {
                  // Default: assume it's message content
                  onChunk(data);
                }
              }
            }
          }
        } catch (err) {
          onError(err as Error);
        }
      })
      .catch((err) => {
        onError(err);
      });

    // Return cleanup function
    return () => {
      // Cleanup handled by reader closure
    };
  },
};

/**
 * Admin API (Superuser only)
 */
export const adminAPI = {
  async getStats(): Promise<import("@/types").AdminStats> {
    return fetchAPI<import("@/types").AdminStats>("/api/v1/admin/stats");
  },

  async listUsers(skip: number = 0, limit: number = 100): Promise<import("@/types").User[]> {
    const params = new URLSearchParams();
    params.append("skip", skip.toString());
    params.append("limit", limit.toString());
    const query = params.toString() ? `?${params.toString()}` : "";
    return fetchAPI<import("@/types").User[]>(`/api/v1/admin/users${query}`);
  },

  async getUserById(userId: string): Promise<import("@/types").User> {
    return fetchAPI<import("@/types").User>(`/api/v1/admin/users/${userId}`);
  },

  async updateUser(userId: string, data: import("@/types").UserAdminUpdate): Promise<import("@/types").User> {
    return fetchAPI<import("@/types").User>(`/api/v1/admin/users/${userId}`, {
      method: "PATCH",
      body: JSON.stringify(data),
    });
  },

  async toggleUserActive(userId: string): Promise<import("@/types").User> {
    return fetchAPI<import("@/types").User>(`/api/v1/admin/users/${userId}/toggle-active`, {
      method: "POST",
    });
  },

  async deleteUser(userId: string): Promise<void> {
    return fetchAPI<void>(`/api/v1/admin/users/${userId}`, {
      method: "DELETE",
    });
  },

  async addBonusScans(
    userId: string,
    bonusScans: number
  ): Promise<import("@/types/subscription").AddBonusScansResponse> {
    return fetchAPI<import("@/types/subscription").AddBonusScansResponse>(
      `/api/v1/admin/users/${userId}/bonus-scans`,
      {
        method: "POST",
        body: JSON.stringify({ bonus_scans: bonusScans }),
      }
    );
  },

  async changeUserPlan(
    userId: string,
    planName: string
  ): Promise<{ user_id: string; old_plan: string; new_plan: string; message: string }> {
    return fetchAPI(`/api/v1/admin/users/${userId}/plan`, {
      method: "PUT",
      body: JSON.stringify({ plan_name: planName }),
    });
  },

  // Pricing management
  async getPricingStats(): Promise<import("@/types").PricingStats> {
    return fetchAPI<import("@/types").PricingStats>("/api/v1/admin/pricing/stats");
  },

  async getPricingCache(
    provider?: string,
    region?: string,
    service?: string,
    skip: number = 0,
    limit: number = 100
  ): Promise<import("@/types").PricingCacheItem[]> {
    const params = new URLSearchParams();
    if (provider) params.append("provider", provider);
    if (region) params.append("region", region);
    if (service) params.append("service", service);
    params.append("skip", skip.toString());
    params.append("limit", limit.toString());
    const query = params.toString() ? `?${params.toString()}` : "";
    return fetchAPI<import("@/types").PricingCacheItem[]>(`/api/v1/admin/pricing/cache${query}`);
  },

  async refreshPricing(): Promise<import("@/types").PricingRefreshResponse> {
    return fetchAPI<import("@/types").PricingRefreshResponse>("/api/v1/admin/pricing/refresh", {
      method: "POST",
    });
  },

  async getRefreshTaskStatus(taskId: string): Promise<import("@/types").PricingRefreshResponse> {
    return fetchAPI<import("@/types").PricingRefreshResponse>(`/api/v1/admin/pricing/refresh/${taskId}`);
  },

  // ML data management
  async getMLStats(): Promise<import("@/types").MLDataStats> {
    return fetchAPI<import("@/types").MLDataStats>("/api/v1/admin/ml-stats");
  },

  async exportMLData(days: number = 90, format: string = "json"): Promise<import("@/types").MLExportResponse> {
    const params = new URLSearchParams();
    params.append("days", days.toString());
    params.append("output_format", format);
    const query = params.toString() ? `?${params.toString()}` : "";
    return fetchAPI<import("@/types").MLExportResponse>(`/api/v1/admin/ml-export${query}`, {
      method: "POST",
    });
  },

  // AWS SES email monitoring
  async getSESMetrics(): Promise<import("@/types").SESMetrics> {
    return fetchAPI<import("@/types").SESMetrics>("/api/v1/admin/ses-metrics");
  },

  async getSESIdentities(): Promise<import("@/types").SESIdentityMetrics[]> {
    return fetchAPI<import("@/types").SESIdentityMetrics[]>("/api/v1/admin/ses-identities");
  },

  // Detection Rules - Admin
  async setAllDetectionRulesToZero(): Promise<{ message: string; resources_updated: number; total_resources: number }> {
    return fetchAPI<{ message: string; resources_updated: number; total_resources: number }>(
      "/api/v1/detection-rules/admin/set-all-to-zero",
      {
        method: "POST",
      }
    );
  },

  // Subscription Management
  async getSubscriptionPlans(): Promise<import("@/types/subscription").SubscriptionPlan[]> {
    return fetchAPI<import("@/types/subscription").SubscriptionPlan[]>("/api/v1/subscriptions/plans");
  },

  async getCurrentSubscription(): Promise<import("@/types/subscription").UserSubscription> {
    return fetchAPI<import("@/types/subscription").UserSubscription>("/api/v1/subscriptions/current");
  },

  async createCheckoutSession(
    request: import("@/types/subscription").CreateCheckoutSessionRequest
  ): Promise<import("@/types/subscription").CreateCheckoutSessionResponse> {
    return fetchAPI<import("@/types/subscription").CreateCheckoutSessionResponse>("/api/v1/subscriptions/create-checkout-session", {
      method: "POST",
      body: JSON.stringify(request),
    });
  },

  async createPortalSession(
    request: import("@/types/subscription").CreatePortalSessionRequest
  ): Promise<import("@/types/subscription").CreatePortalSessionResponse> {
    return fetchAPI<import("@/types/subscription").CreatePortalSessionResponse>("/api/v1/subscriptions/create-portal-session", {
      method: "POST",
      body: JSON.stringify(request),
    });
  },
};

// Default export with all API methods
/**
 * Unified findings (V0-09, V0-10). Free plans get redacted rows and cannot
 * change anything (403).
 */
export const findingsAPI = {
  /** Ranked actions, health score and totals (V0-12). Free plans get 3 actions. */
  async listPriorityActions(
    limit: number,
    offset: number,
    cloudAccountId?: string
  ): Promise<import("@/types/actions").ActionPage> {
    const account = cloudAccountId ? `&cloud_account_id=${cloudAccountId}` : "";
    return fetchAPI(`/api/v1/actions?limit=${limit}&offset=${offset}${account}`);
  },

  /** One health score per week (V1-02). Free plans only get the latest one. */
  async scoreHistory(): Promise<import("@/types/scoreHistory").ScoreHistory> {
    return fetchAPI("/api/v1/health-score/history");
  },

  async listFindings(
    filters: import("@/types/findings").FindingFilters = {}
  ): Promise<import("@/types/findings").FindingPage> {
    return fetchAPI(`/api/v1/findings${findingsQuery(filters)}`);
  },

  async getFinding(id: string): Promise<import("@/types/findings").Finding> {
    return fetchAPI(`/api/v1/findings/${encodeURIComponent(id)}`);
  },

  async changeFindingStatus(
    findingId: string,
    change: import("@/types/findings").StatusChange
  ): Promise<import("@/types/findings").Finding> {
    return fetchAPI(`/api/v1/findings/${findingId}/status`, {
      method: "PATCH",
      body: JSON.stringify(change),
    });
  },

  async correctResource(
    resourceId: string,
    correction: import("@/types/findings").ResourceCorrection
  ): Promise<import("@/types/findings").CorrectedResource> {
    return fetchAPI(`/api/v1/assets/${resourceId}`, {
      method: "PATCH",
      body: JSON.stringify(correction),
    });
  },
};

/** Alert settings and the links received by email (V1-04). */
export const notificationsAPI = {
  async settings(): Promise<import("@/types/notifications").NotificationSettings> {
    return fetchAPI("/api/v1/notifications/settings");
  },

  async updatePreferences(
    changes: Partial<import("@/types/notifications").AlertPreferences>
  ): Promise<import("@/types/notifications").AlertPreferences> {
    return fetchAPI("/api/v1/notifications/preferences", {
      method: "PATCH",
      body: JSON.stringify(changes),
    });
  },

  async createRule(
    rule: import("@/types/notifications").AlertRuleCreate
  ): Promise<import("@/types/notifications").AlertRule> {
    return fetchAPI("/api/v1/notifications/rules", {
      method: "POST",
      body: JSON.stringify(rule),
    });
  },

  async deleteRule(id: string): Promise<void> {
    return fetchAPI(`/api/v1/notifications/rules/${id}`, { method: "DELETE" });
  },

  async resendConfirmation(id: string): Promise<void> {
    return fetchAPI(`/api/v1/notifications/rules/${id}/resend`, { method: "POST" });
  },

  async confirm(token: string): Promise<void> {
    return fetchAPI("/api/v1/notifications/confirm", {
      method: "POST",
      body: JSON.stringify({ token }),
    });
  },

  async unsubscribe(token: string, everything: boolean): Promise<void> {
    await fetchAPI("/api/v1/notifications/unsubscribe", {
      method: "POST",
      body: JSON.stringify({ token, everything }),
    });
  },
};

/** Tokens of third-party services (rule 7.3). No answer ever holds a token. */
export const serviceTokensAPI = {
  async list(): Promise<import("@/types/serviceTokens").ServiceTokens> {
    return fetchAPI("/api/v1/service-tokens");
  },

  async add(
    service: import("@/types/serviceTokens").TokenServiceName,
    token: string
  ): Promise<import("@/types/serviceTokens").ServiceToken> {
    return fetchAPI("/api/v1/service-tokens", {
      method: "POST",
      body: JSON.stringify({ service, token }),
    });
  },

  async replace(
    id: string,
    token: string
  ): Promise<import("@/types/serviceTokens").ServiceToken> {
    return fetchAPI(`/api/v1/service-tokens/${id}`, {
      method: "PUT",
      body: JSON.stringify({ token }),
    });
  },

  async revoke(id: string): Promise<void> {
    return fetchAPI(`/api/v1/service-tokens/${id}`, { method: "DELETE" });
  },
};

/** Slack and Teams channels that receive alerts (V1-04). */
export const chatChannelsAPI = {
  async list(): Promise<import("@/types/chatChannels").ChatChannels> {
    return fetchAPI("/api/v1/notifications/channels");
  },

  /** The Slack page where the user accepts and chooses a channel. */
  async startSlack(): Promise<{ url: string }> {
    return fetchAPI("/api/v1/notifications/channels/slack/start", { method: "POST" });
  },

  async finishSlack(
    code: string,
    state: string,
    locale: import("@/i18n/config").Locale
  ): Promise<import("@/types/chatChannels").ChatChannel> {
    return fetchAPI("/api/v1/notifications/channels/slack/finish", {
      method: "POST",
      body: JSON.stringify({ code, state, locale }),
    });
  },

  async connectTeams(
    connection: import("@/types/chatChannels").TeamsConnection
  ): Promise<import("@/types/chatChannels").ChatChannel> {
    return fetchAPI("/api/v1/notifications/channels/teams", {
      method: "POST",
      body: JSON.stringify(connection),
    });
  },

  async update(
    id: string,
    changes: Partial<import("@/types/notifications").AlertPreferences>
  ): Promise<import("@/types/chatChannels").ChatChannel> {
    return fetchAPI(`/api/v1/notifications/channels/${id}`, {
      method: "PATCH",
      body: JSON.stringify(changes),
    });
  },

  async test(id: string): Promise<void> {
    return fetchAPI(`/api/v1/notifications/channels/${id}/test`, { method: "POST" });
  },

  async disconnect(id: string): Promise<{ revoked: boolean }> {
    return fetchAPI(`/api/v1/notifications/channels/${id}`, { method: "DELETE" });
  },
};

/** Monthly executive reports (V1-03). Paid plans only. */
export const reportsAPI = {
  async list(): Promise<import("@/types/reports").ReportList> {
    return fetchAPI("/api/v1/reports");
  },

  /** Ask for the report of last month. A worker builds it: the list tells when. */
  async create(
    locale: import("@/types/reports").ReportLocale
  ): Promise<import("@/types/reports").Report> {
    return fetchAPI("/api/v1/reports", { method: "POST", body: JSON.stringify({ locale }) });
  },

  async changeSettings(
    change: import("@/types/reports").ReportSettingsChange
  ): Promise<import("@/types/reports").ReportSettings> {
    return fetchAPI("/api/v1/reports/settings", {
      method: "PATCH",
      body: JSON.stringify(change),
    });
  },

  /** Save the PDF. The file needs the session, so a plain link cannot fetch it. */
  async download(report: import("@/types/reports").Report): Promise<void> {
    const url = `${API_URL}/api/v1/reports/${report.id}/pdf`;
    let response = await fetchPatiently(url, { headers: buildHeaders({}, getAuthToken()) });
    if (response.status === 401) {
      await performTokenRefresh();
      response = await fetchPatiently(url, { headers: buildHeaders({}, getAuthToken()) });
    }
    if (!response.ok) throw new APIError(response.status, "Download failed");
    const name = attachmentName(
      response.headers.get("Content-Disposition"),
      `cutcosts-${report.period}-${report.locale}.pdf`
    );
    const file = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = file;
    link.download = name;
    link.click();
    // Later: some browsers read the file after the click returns.
    setTimeout(() => URL.revokeObjectURL(file), 60_000);
  },

  /** Public: the signed token of the email is enough. */
  async unsubscribe(token: string): Promise<void> {
    const query = new URLSearchParams({ token });
    return fetchAPI(`/api/v1/reports/unsubscribe?${query}`, { method: "POST" });
  },
};

/** Public demo (V0-19): the same lists on made-up data. No account, read only. */
export const demoAPI = {
  async listPriorityActions(
    limit: number,
    offset: number
  ): Promise<import("@/types/actions").ActionPage> {
    return fetchAPI(`/api/v1/demo/actions?limit=${limit}&offset=${offset}`);
  },

  async listFindings(
    filters: import("@/types/findings").FindingFilters = {}
  ): Promise<import("@/types/findings").FindingPage> {
    return fetchAPI(`/api/v1/demo/findings${findingsQuery(filters)}`);
  },
};

const api = {
  ...authAPI,
  ...accountsAPI,
  ...scansAPI,
  ...resourcesAPI,
  ...impactAPI,
  ...preferencesAPI,
  ...chatAPI,
  ...adminAPI,
  ...findingsAPI,
};

export default api;
export { APIError, clearAuthTokens, getAuthToken, performTokenRefresh, setAuthTokens };
