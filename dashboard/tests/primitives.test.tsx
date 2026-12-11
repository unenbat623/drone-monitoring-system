import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Badge, bytes, FilterBar, Pagination, ResultState } from "../components/primitives";

afterEach(cleanup);

describe("monitoring UI primitives", () => {
  it("pairs status color with readable text", () => {
    render(<><Badge value="delivered" /><Badge value="dead" text="Failed" /></>);
    expect(screen.getByText("Delivered").className).toContain("good");
    expect(screen.getByText("Failed").className).toContain("bad");
  });

  it("keeps pagination within the reported bounds", () => {
    const change = vi.fn();
    const { rerender } = render(<Pagination offset={0} limit={8} total={12} onChange={change} />);
    expect(screen.getByText("1–8 of 12")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Previous page" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(change).toHaveBeenCalledWith(8);
    rerender(<Pagination offset={8} limit={8} total={12} onChange={change} />);
    expect(screen.getByText("9–12 of 12")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Next page" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("supports labelled search, loading, and retry", () => {
    const search = vi.fn();
    const retry = vi.fn();
    const { rerender } = render(<><FilterBar q="" setQ={search} name="detections" /><ResultState loading /></>);
    fireEvent.change(screen.getByRole("textbox", { name: "Search detections" }), { target: { value: "east" } });
    expect(search).toHaveBeenCalledWith("east");
    expect(screen.getByRole("status").textContent).toContain("Loading");
    rerender(<ResultState error="Monitoring unavailable" reload={retry} />);
    expect(screen.getByRole("alert").textContent).toContain("Monitoring unavailable");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledOnce();
    expect(bytes(4096)).toBe("4.0 KiB");
  });
});
