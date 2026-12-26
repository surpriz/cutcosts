import sitemap from "../../app/sitemap";

describe("sitemap", () => {
  const urls = sitemap().map((entry) => entry.url);

  it("lists the security page", () => {
    expect(urls).toContain("https://cutcosts.tech/security");
  });

  it("lists each page once", () => {
    expect(new Set(urls).size).toBe(urls.length);
  });
});
