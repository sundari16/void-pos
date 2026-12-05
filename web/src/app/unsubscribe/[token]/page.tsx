import { Unsubscribe } from "@/components/online/Unsubscribe";

// The link in every campaign message. Next hands the token over as a promise; the client
// component does the unsubscribing, so a mail scanner that only fetches the page changes
// nothing.
export default async function UnsubscribePage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return <Unsubscribe token={token} />;
}
