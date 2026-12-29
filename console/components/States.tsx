export function Loading() {
  return <p className="muted" role="status">Loading…</p>;
}

export function ErrorBox({ message, retry }: { message: string; retry: () => void }) {
  return (
    <div className="notice bad" role="alert">
      <p>{message}</p>
      <button onClick={retry}>Try again</button>
    </div>
  );
}
