module.exports = {
  content: ["./index.html", "./renderer/**/*.{ts,tsx}"],
  theme: {
    fontFamily: {
      sans: ["var(--font-family-sans)"],
      mono: ["var(--font-family-mono)"],
    },
    fontWeight: {
      normal: "var(--font-weight-regular)",
      medium: "var(--font-weight-regular)",
      semibold: "var(--font-weight-bold)",
      bold: "var(--font-weight-bold)",
    },
    extend: {},
  },
  plugins: [],
};
