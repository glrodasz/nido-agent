/** The outline of a title card while picks load: the same poster and lines, nothing to read. */
export default function SkeletonCard() {
  return (
    <div class="card card-skeleton" aria-hidden="true">
      <div class="card-poster">
        <div class="skeleton skeleton-poster" />
      </div>
      <div class="card-body">
        <div class="skeleton skeleton-title" />
        <div class="skeleton skeleton-line skeleton-short" />
        <div class="skeleton skeleton-line" />
        <div class="skeleton skeleton-line skeleton-mid" />
      </div>
      <div class="card-rest">
        <div class="skeleton skeleton-button" />
        <div class="skeleton skeleton-line skeleton-short" />
      </div>
    </div>
  );
}
