import { API_URL } from "./apiUrl";

// Sends the recorded clip to the backend, which identifies it with ACRCloud.
// The ACRCloud credentials stay on the server.
export async function recognizeSong(audioBlob: Blob) {
  const formData = new FormData();
  formData.append("sample", audioBlob, "audio.wav");

  try {
    const response = await fetch(`${API_URL}/recognize-song`, {
      method: "POST",
      body: formData,
    });

    const result = await response.json();

    if (result?.status === "success") {
      return { song_title: result.song_title, artist: result.artist };
    }

    return null;
  } catch (error) {
    return null;
  }
}
