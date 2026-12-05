/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        sand: "#FAF8F5",
        ink: "#1C1B1A",
        tealbrand: "#1F6F78",
        leaf: "#2E7D5B",
        amberbrand: "#B7791F",
        crimson: "#B23A3A",
      },
    },
  },
  plugins: [],
};
