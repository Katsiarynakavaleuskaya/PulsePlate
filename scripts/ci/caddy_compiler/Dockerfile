FROM golang@sha256:22fd5e8c283a9b316d354936249e36b061c10f6861331230732988d7c39ad3af
ARG SOURCE_DATE_EPOCH
RUN --network=none --mount=type=tmpfs,target=/root --mount=type=bind,target=/inputs,readonly sh /inputs/repair.sh
