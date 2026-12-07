# apps/web (R3): a Next.js production image built and run with pnpm.
FROM node:22-alpine AS base
WORKDIR /app
# `corepack enable` alone doesn't fetch the pinned package manager -- that happens lazily on first
# use, which means a flaky-network fetch on every container start (incl. at runtime in `runner`).
# `corepack prepare --activate` fetches and caches it into the image at build time instead.
RUN corepack enable && corepack prepare pnpm@11.5.2 --activate

FROM base AS deps
COPY package.json pnpm-lock.yaml ./
# A longer network timeout and more retries than pnpm's defaults: several large tarballs (next,
# @next/swc-*) time out on a slow connection otherwise. The cache mount persists pnpm's content
# store across builds (mirroring the `uv` cache mount in deploy/Dockerfile) -- without it, every
# `pnpm` invocation re-verifies and re-downloads every package from the registry from scratch, even
# when node_modules is already populated, which doubled install time in the `builder` stage below.
RUN --mount=type=cache,target=/root/.local/share/pnpm/store \
    pnpm config set fetch-timeout 300000 && pnpm config set fetch-retries 5 \
    && pnpm install --frozen-lockfile

FROM base AS builder
ARG NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
ENV NEXT_PUBLIC_API_BASE_URL=${NEXT_PUBLIC_API_BASE_URL}
ARG NEXT_PUBLIC_MCP_ONLY_MODE=false
ENV NEXT_PUBLIC_MCP_ONLY_MODE=${NEXT_PUBLIC_MCP_ONLY_MODE}
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN --mount=type=cache,target=/root/.local/share/pnpm/store pnpm run build

FROM base AS runner
ENV NODE_ENV=production
COPY --from=builder /app/public ./public
COPY --from=builder /app/.next ./.next
COPY --from=builder /app/node_modules ./node_modules
COPY --from=builder /app/package.json ./package.json
EXPOSE 3000
# Not `pnpm run start`: pnpm re-verifies the lockfile against its supply-chain policy (a network
# round-trip per dependency) on every invocation, including at container start, with nothing left
# to install -- that turns every restart into a slow/flaky-network operation for no reason. Calling
# the already-installed `next` binary directly skips pnpm (and that check) entirely at runtime.
CMD ["node_modules/.bin/next", "start"]
