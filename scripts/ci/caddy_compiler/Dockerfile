FROM golang@sha256:6fa4e6dc2fc42920e53eb6b6a7e928155dc68282060f0901ec3cdd134c3a0eb5
ARG SOURCE_DATE_EPOCH
RUN --network=none --mount=type=bind,target=/inputs,readonly sh /inputs/repair.sh
