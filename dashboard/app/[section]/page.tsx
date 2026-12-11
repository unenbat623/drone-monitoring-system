import { notFound } from "next/navigation";
import { Dashboard } from "../../components/dashboard";
import { sections } from "../../components/navigation";

export const dynamicParams = false;
export function generateStaticParams() {
  return sections.filter((section) => section !== "overview").map((section) => ({ section }));
}

export default async function Page({ params }: { params: Promise<{ section: string }> }) {
  const { section } = await params;
  const selected = sections.find((item) => item === section);
  if (!selected || selected === "overview") notFound();
  return <Dashboard section={selected} />;
}
