"use strict";

const weather = document.querySelector("[data-weather-card]");
const weatherStatus = weather.querySelector("[data-weather-status]");
const weatherReading = weather.querySelector("[data-weather-reading]");
const temperature = weather.querySelector("[data-weather-temperature]");
const condition = weather.querySelector("[data-weather-condition]");
const city = weather.querySelector("[data-weather-city]");
const updatedLabel = weather.querySelector("[data-weather-updated-label]");
const updatedAt = weather.querySelector("[data-weather-updated]");
const locationControls = weather.querySelector("[data-weather-location]");
const locationButton = weather.querySelector("[data-weather-use-location]");
const locationStatus = weather.querySelector("[data-weather-location-status]");
const formatObservation = new Intl.DateTimeFormat(undefined, {
  month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
});
let usingDeviceLocation = false;

function showConditions(reading) {
  temperature.textContent = `${Math.round(reading.temperature_f)} °F`;
  condition.textContent = reading.conditions;
  city.textContent = reading.city;
  updatedLabel.textContent = reading.stale ? "Last received" : "Updated";
  updatedAt.dateTime = reading.observed_at;
  updatedAt.textContent = formatObservation.format(new Date(reading.observed_at));
  weatherReading.hidden = false;
  weatherStatus.textContent = reading.stale ? "Showing the last available reading." : "";
}

async function loadSavedCity() {
  try {
    const response = await fetch("/weather/conditions", {
      mode: "same-origin", cache: "no-store", redirect: "error",
    });
    if (response.status === 204) {
      if (!usingDeviceLocation) weatherStatus.textContent = "Choose a city in Weather settings.";
      return;
    }
    if (!response.ok) throw new Error("Weather request failed.");
    const reading = await response.json();
    if (!usingDeviceLocation) showConditions(reading);
  } catch {
    if (!usingDeviceLocation) weatherStatus.textContent = "Weather is temporarily unavailable.";
  }
}

function findLocation() {
  return new Promise((resolve, reject) => {
    navigator.geolocation.getCurrentPosition(resolve, reject, {
      enableHighAccuracy: false, maximumAge: 0, timeout: 8_000,
    });
  });
}

async function useLocation() {
  if (locationButton.disabled) return;
  locationButton.disabled = true;
  locationStatus.textContent = "Finding your location…";
  try {
    const { coords } = await findLocation();
    const response = await fetch("/weather/current-location", {
      method: "POST",
      mode: "same-origin",
      cache: "no-store",
      redirect: "error",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": weather.dataset.weatherCsrf },
      body: JSON.stringify({
        latitude: Math.round(coords.latitude * 10) / 10,
        longitude: Math.round(coords.longitude * 10) / 10,
      }),
    });
    if (!response.ok) throw new Error("Weather request failed.");
    const reading = await response.json();
    showConditions(reading);
    usingDeviceLocation = true;
    locationStatus.textContent = "Using your approximate location for this view.";
  } catch (error) {
    locationStatus.textContent = error.code === 1
      ? "Location access is blocked. You can use a city from Weather settings."
      : "Couldn’t load weather for your location. You can use a city from Weather settings.";
  } finally {
    locationButton.disabled = false;
  }
}

if (window.isSecureContext && navigator.geolocation) {
  locationControls.hidden = false;
  locationButton.addEventListener("click", useLocation);
}
void loadSavedCity();
