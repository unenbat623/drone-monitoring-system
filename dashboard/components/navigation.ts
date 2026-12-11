export const sections = ["overview", "detections", "recordings", "notifications", "devices", "settings"] as const;
export type Section = typeof sections[number];
export const label = (value: string) => value.charAt(0).toUpperCase() + value.slice(1);
