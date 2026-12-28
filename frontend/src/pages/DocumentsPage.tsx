import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";

import { ApiClientError, type DocumentSummary } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { DocumentUploadCard } from "../components/DocumentUploadCard";
import { GdprErasurePanel } from "../components/GdprErasurePanel";
import { TrustBadge } from "../components/TrustBadge";

export function DocumentsPage() {
  const { apiClient, session } = useAuth();
  const queryClient = useQueryClient();
  const isAdmin = session?.role === "admin";

  const [subjectFilterInput, setSubjectFilterInput] = useState("");
  const [appliedSubjectFilter, setAppliedSubjectFilter] = useState("");
  const [tenantFilterInput, setTenantFilterInput] = useState("");
  const [appliedTenantFilter, setAppliedTenantFilter] = useState("");

  const [pendingDeleteDocId, setPendingDeleteDocId] = useState<string | null>(null);
  const [statusNotice, setStatusNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [prefillErasureSubject, setPrefillErasureSubject] = useState<string | null>(null);

  const documentsQuery = useQuery({
    queryKey: [
      "documents",
      {
        dataSubjectId: appliedSubjectFilter,
        tenantId: isAdmin ? appliedTenantFilter : "",
      },
    ],
    queryFn: () =>
      apiClient.listDocuments({
        dataSubjectId: appliedSubjectFilter || undefined,
        tenantId: isAdmin && appliedTenantFilter ? appliedTenantFilter : undefined,
      }),
  });

  const deleteMutation = useMutation({
    mutationFn: (docId: string) => apiClient.deleteDocument(docId),
    onSuccess: (res) => {
      setPendingDeleteDocId(null);
      setActionError(null);
      const count = res.deleted_chunk_ids?.length ?? 0;
      setStatusNotice(
        `Deleted document ${res.doc_id} (${count} ${count === 1 ? "chunk" : "chunks"} removed).`,
      );
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
    onError: (err: unknown) => {
      setPendingDeleteDocId(null);
      setStatusNotice(null);
      if (err instanceof ApiClientError) {
        setActionError(`${err.message}${err.runId ? ` (ref: ${err.runId})` : ""}`);
      } else {
        setActionError("Unable to delete document.");
      }
    },
  });

  function handleFilterSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAppliedSubjectFilter(subjectFilterInput.trim());
    if (isAdmin) {
      setAppliedTenantFilter(tenantFilterInput.trim());
    }
  }

  function handleClearFilters() {
    setSubjectFilterInput("");
    setAppliedSubjectFilter("");
    setTenantFilterInput("");
    setAppliedTenantFilter("");
  }

  const items: DocumentSummary[] = useMemo(
    () => documentsQuery.data?.items ?? [],
    [documentsQuery.data?.items],
  );
  const total = documentsQuery.data?.total ?? items.length;
  const hasActiveFilters = Boolean(appliedSubjectFilter || (isAdmin && appliedTenantFilter));

  const visibleSubjects = useMemo(() => {
    const unique = new Set<string>();
    for (const doc of items) {
      if (doc.data_subject_id && doc.data_subject_id.trim()) {
        unique.add(doc.data_subject_id.trim());
      }
    }
    return Array.from(unique).sort();
  }, [items]);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold text-slate-900">Documents &amp; GDPR</h1>
        <p className="mt-1 text-sm text-slate-600">
          Upload tenant-scoped RAG documents, inspect indexed chunks and trust levels, filter by
          data subject, and execute verifiable GDPR Art. 17 erasure.
        </p>
      </div>

      <DocumentUploadCard
        onIngestionCompleted={(job) => {
          setActionError(null);
          setStatusNotice(
            `Ingested ${job.filename} (${job.doc_id}, ${job.chunks_indexed} ${
              job.chunks_indexed === 1 ? "chunk" : "chunks"
            }).`,
          );
          void queryClient.invalidateQueries({ queryKey: ["documents"] });
        }}
      />

      <section
        aria-label="Indexed tenant documents"
        className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-slate-900">Indexed Documents</h2>
            <p className="mt-0.5 text-xs text-slate-500">
              Showing documents authorized for{" "}
              <span className="font-mono font-medium text-slate-700">
                {session?.tenantId ?? (isAdmin ? "all tenants (admin)" : "current session")}
              </span>
              .
            </p>
          </div>
          {documentsQuery.isSuccess && (
            <span className="rounded-full bg-slate-100 px-3 py-1 font-mono text-xs font-semibold text-slate-700">
              {total} {total === 1 ? "document" : "documents"}
            </span>
          )}
        </div>

        <form onSubmit={handleFilterSubmit} className="flex flex-wrap items-end gap-3">
          <div className="min-w-[220px] flex-1">
            <label
              htmlFor="documents-subject-filter"
              className="block text-xs font-semibold uppercase tracking-wide text-slate-500"
            >
              Filter by data_subject_id
            </label>
            <input
              id="documents-subject-filter"
              type="search"
              value={subjectFilterInput}
              onChange={(e) => setSubjectFilterInput(e.target.value)}
              placeholder="e.g. subject-maria-garcia"
              className="mt-1.5 w-full rounded-xl border border-slate-300 bg-slate-50/50 px-3.5 py-2 text-sm text-slate-900 placeholder-slate-400 focus:border-indigo-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
            />
          </div>

          {isAdmin && (
            <div className="w-full sm:w-48">
              <label
                htmlFor="documents-tenant-filter"
                className="block text-xs font-semibold uppercase tracking-wide text-slate-500"
              >
                Tenant filter
              </label>
              <input
                id="documents-tenant-filter"
                type="text"
                value={tenantFilterInput}
                onChange={(e) => setTenantFilterInput(e.target.value)}
                placeholder="All tenants"
                className="mt-1.5 w-full rounded-xl border border-slate-300 bg-slate-50/50 px-3 py-2 text-sm text-slate-900 placeholder-slate-400 focus:border-indigo-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
              />
            </div>
          )}

          <div className="flex items-center gap-2">
            <button
              type="submit"
              className="rounded-xl bg-indigo-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              Filter
            </button>
            {(hasActiveFilters || subjectFilterInput || tenantFilterInput) && (
              <button
                type="button"
                onClick={handleClearFilters}
                className="rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
              >
                Clear
              </button>
            )}
          </div>
        </form>

        {visibleSubjects.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            <span className="text-slate-500">Quick subject filter:</span>
            {visibleSubjects.map((subject) => (
              <button
                key={subject}
                type="button"
                onClick={() => {
                  setSubjectFilterInput(subject);
                  setAppliedSubjectFilter(subject);
                }}
                className={`rounded-full border px-2.5 py-0.5 font-mono text-[11px] transition ${
                  appliedSubjectFilter === subject
                    ? "border-indigo-500 bg-indigo-50 font-semibold text-indigo-800"
                    : "border-slate-200 bg-slate-50 text-slate-700 hover:border-indigo-300"
                }`}
              >
                {subject}
              </button>
            ))}
          </div>
        )}

        {statusNotice && (
          <div
            role="status"
            data-testid="documents-status-banner"
            className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs font-medium text-emerald-900"
          >
            {statusNotice}
          </div>
        )}

        {actionError && (
          <div
            role="alert"
            data-testid="documents-action-error"
            className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-medium text-rose-900"
          >
            {actionError}
          </div>
        )}

        {documentsQuery.isLoading ? (
          <p className="py-6 text-center text-sm text-slate-500">Loading tenant documents...</p>
        ) : documentsQuery.isError ? (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-800"
          >
            <span>
              {documentsQuery.error instanceof ApiClientError
                ? documentsQuery.error.message
                : "Failed to load tenant documents."}
            </span>
            <button
              type="button"
              onClick={() => {
                void documentsQuery.refetch();
              }}
              className="rounded-lg border border-rose-300 bg-white px-3 py-1 font-semibold text-rose-700 hover:bg-rose-100"
            >
              Retry
            </button>
          </div>
        ) : items.length === 0 ? (
          <div
            data-testid="documents-empty-state"
            className="rounded-xl border border-dashed border-slate-200 bg-slate-50/70 p-8 text-center"
          >
            <p className="text-sm font-semibold text-slate-900">
              {hasActiveFilters
                ? "No documents match the selected filters"
                : "No documents indexed for this tenant"}
            </p>
            <p className="mt-1 text-xs text-slate-500">
              {hasActiveFilters
                ? "Clear the data_subject_id filter to inspect all tenant documents."
                : "Upload a Markdown, text, or PDF document above to make it searchable via RAG."}
            </p>
            {hasActiveFilters && (
              <button
                type="button"
                onClick={handleClearFilters}
                className="mt-3 rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100"
              >
                Clear filters
              </button>
            )}
          </div>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-slate-200">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                <tr>
                  <th scope="col" className="px-4 py-3">
                    Document
                  </th>
                  <th scope="col" className="px-4 py-3">
                    Trust Level
                  </th>
                  <th scope="col" className="px-4 py-3">
                    Tenant
                  </th>
                  <th scope="col" className="px-4 py-3">
                    Data Subject
                  </th>
                  <th scope="col" className="px-4 py-3 text-right">
                    Chunks
                  </th>
                  <th scope="col" className="px-4 py-3 text-right">
                    Actions
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {items.map((doc) => {
                  const isGlobal = !doc.tenant_id;
                  const canDelete = isAdmin || !isGlobal;
                  const isConfirming = pendingDeleteDocId === doc.doc_id;
                  const isDeletingThis =
                    deleteMutation.isPending && deleteMutation.variables === doc.doc_id;

                  return (
                    <tr
                      key={doc.doc_id}
                      data-testid={`document-row-${doc.doc_id}`}
                      className="hover:bg-slate-50/70"
                    >
                      <td className="px-4 py-3.5 align-top">
                        <p className="font-medium text-slate-900">{doc.title}</p>
                        <div className="mt-1 flex flex-wrap items-center gap-2 font-mono text-xs text-slate-500">
                          <span>{doc.doc_id}</span>
                          {doc.source_file && (
                            <>
                              <span>·</span>
                              <span>{doc.source_file}</span>
                            </>
                          )}
                        </div>
                      </td>
                      <td className="px-4 py-3.5 align-top">
                        <TrustBadge level={doc.trust_level} />
                      </td>
                      <td className="px-4 py-3.5 align-top">
                        <span
                          className={`rounded-md px-2 py-0.5 font-mono text-xs ${
                            isGlobal
                              ? "bg-indigo-50 text-indigo-800"
                              : "bg-slate-100 text-slate-700"
                          }`}
                        >
                          {doc.tenant_id ?? "global"}
                        </span>
                      </td>
                      <td className="px-4 py-3.5 align-top">
                        {doc.data_subject_id ? (
                          <span className="rounded-md bg-amber-50 px-2 py-0.5 font-mono text-xs text-amber-900">
                            {doc.data_subject_id}
                          </span>
                        ) : (
                          <span className="text-xs text-slate-400">None</span>
                        )}
                      </td>
                      <td className="px-4 py-3.5 text-right align-top font-mono text-xs text-slate-800">
                        {doc.chunk_count}
                      </td>
                      <td className="px-4 py-3.5 text-right align-top">
                        <div className="inline-flex flex-wrap items-center justify-end gap-2">
                          {doc.data_subject_id && (
                            <button
                              type="button"
                              onClick={() => setPrefillErasureSubject(doc.data_subject_id ?? null)}
                              className="rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-1 text-xs font-semibold text-amber-900 transition hover:bg-amber-100"
                            >
                              Erase subject
                            </button>
                          )}

                          {canDelete ? (
                            isConfirming ? (
                              <>
                                <button
                                  type="button"
                                  disabled={isDeletingThis}
                                  onClick={() => deleteMutation.mutate(doc.doc_id)}
                                  className="rounded-lg bg-rose-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-rose-500 disabled:opacity-60"
                                >
                                  {isDeletingThis ? "Deleting..." : "Confirm"}
                                </button>
                                <button
                                  type="button"
                                  disabled={isDeletingThis}
                                  onClick={() => setPendingDeleteDocId(null)}
                                  className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs font-medium text-slate-600 hover:bg-slate-100"
                                >
                                  Cancel
                                </button>
                              </>
                            ) : (
                              <button
                                type="button"
                                aria-label={`Delete document ${doc.doc_id}`}
                                onClick={() => {
                                  setActionError(null);
                                  setPendingDeleteDocId(doc.doc_id);
                                }}
                                className="rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-1 text-xs font-semibold text-rose-700 transition hover:bg-rose-100"
                              >
                                Delete
                              </button>
                            )
                          ) : (
                            <span className="text-xs text-slate-400">Read-only</span>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <GdprErasurePanel
        prefillSubjectId={prefillErasureSubject}
        onErasureCompleted={(receipt) => {
          setStatusNotice(`GDPR Art. 17 erasure completed for ${receipt.data_subject_id}.`);
          void queryClient.invalidateQueries({ queryKey: ["documents"] });
          void queryClient.invalidateQueries({ queryKey: ["runs"] });
        }}
      />
    </div>
  );
}
