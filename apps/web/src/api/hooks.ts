/**
 * TanStack Query hooks wrapping the generated client (SPEC-003 R6). The pattern every later spec
 * follows: a `queryKey`, a `queryFn`/`mutationFn` that calls `apiClient.<METHOD>` and passes the
 * result through `unwrap()`, and (for anything that can change auth state) an `onSuccess` that
 * updates the CSRF token and/or query cache.
 */

import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from "@tanstack/react-query";

import { ApiError, apiClient, unwrap } from "./client";
import { setCsrfToken } from "./csrf";
import type { components } from "./schema";

export type MeResponse = components["schemas"]["MeResponse"];
export type LoginRequest = components["schemas"]["LoginRequest"];
export type LoginResponse = components["schemas"]["LoginResponse"];

export const ME_QUERY_KEY = ["auth", "me"] as const;

/** `GET /v1/auth/me`: the signed-in user, and (R7) a fresh CSRF token kept in memory. */
export function useMe(): UseQueryResult<MeResponse, ApiError> {
  return useQuery({
    queryKey: ME_QUERY_KEY,
    queryFn: async () => {
      const result = await apiClient.GET("/v1/auth/me");
      const me = unwrap(result);
      setCsrfToken(me.csrf_token);
      return me;
    },
    retry: false,
    staleTime: 60_000,
  });
}

export function useLogin() {
  const queryClient = useQueryClient();
  return useMutation<LoginResponse, ApiError, LoginRequest>({
    mutationFn: async (body) => {
      const result = await apiClient.POST("/v1/auth/login", { body });
      return unwrap(result);
    },
    onSuccess: (data) => {
      setCsrfToken(data.csrf_token);
      queryClient.setQueryData(ME_QUERY_KEY, {
        ...data.user,
        csrf_token: data.csrf_token,
      } satisfies MeResponse);
    },
  });
}

export function useLogout() {
  const queryClient = useQueryClient();
  return useMutation<void, ApiError, void>({
    mutationFn: async () => {
      const result = await apiClient.POST("/v1/auth/logout");
      unwrap(result);
    },
    onSuccess: () => {
      setCsrfToken(null);
      queryClient.clear();
    },
  });
}
